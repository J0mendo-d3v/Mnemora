"""HTTP tests for `POST /v1/memory/ingest` (S7, S8, D3, D4)."""

import uuid
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from memory_api_support import connection, counts, curator, payload
from mnemora.api import create_app
from mnemora.config.settings import Settings
from mnemora.memory.normalization import content_hash


@pytest.fixture
def client(tmp_settings: Settings) -> Iterator[TestClient]:
    app = create_app(tmp_settings)
    with TestClient(app, base_url="http://127.0.0.1") as test_client:
        yield test_client


def test_ingest_new_memory_returns_201_with_candidate_state(
    client: TestClient, tmp_settings: Settings
) -> None:
    response = client.post("/v1/memory/ingest", json=payload())

    assert response.status_code == 201
    body = response.json()
    assert set(body) == {"memory_id", "state", "duplicate", "suggested_kind"}
    assert uuid.UUID(body["memory_id"]).version == 4
    assert body["state"] == "CANDIDATE"
    assert body["duplicate"] is False
    assert counts(tmp_settings) == {
        "memory_items": 1,
        "memory_versions": 1,
        "memory_sources": 1,
        "memory_evidence": 1,
        "memory_events": 1,
        "memory_idempotency": 1,
        "memory_fts": 1,
    }


def test_ingest_idempotent_replay_returns_200_same_id_and_no_new_rows(
    client: TestClient, tmp_settings: Settings
) -> None:
    first = client.post("/v1/memory/ingest", json=payload())
    assert first.status_code == 201
    before = counts(tmp_settings)

    replay = client.post("/v1/memory/ingest", json=payload())

    assert replay.status_code == 200
    assert replay.json() == {
        "memory_id": first.json()["memory_id"],
        "state": "CANDIDATE",
        "duplicate": True,
        "suggested_kind": None,
    }
    assert counts(tmp_settings) == before


def test_ingest_replayed_key_with_different_content_returns_409_and_writes_nothing(
    client: TestClient, tmp_settings: Settings
) -> None:
    first = client.post("/v1/memory/ingest", json=payload())
    assert first.status_code == 201
    memory_id = first.json()["memory_id"]
    before = counts(tmp_settings)
    with connection(tmp_settings) as conn:
        before_versions = [
            tuple(row) for row in conn.execute("SELECT content, content_hash FROM memory_versions")
        ]
        before_items = [tuple(row) for row in conn.execute("SELECT content_hash FROM memory_items")]

    conflict = client.post(
        "/v1/memory/ingest",
        json=payload(
            content="different content for the same key",
            idempotency_key="key-1",
            evidence_refs=["artifact-1", "session-1"],
        ),
    )

    assert conflict.status_code == 409
    assert conflict.json() == {"detail": "idempotency key already used for a different request"}
    assert counts(tmp_settings) == before
    with connection(tmp_settings) as conn:
        assert [
            tuple(row) for row in conn.execute("SELECT content, content_hash FROM memory_versions")
        ] == before_versions
        assert [
            tuple(row) for row in conn.execute("SELECT content_hash FROM memory_items")
        ] == before_items
        detail = conn.execute(
            "SELECT content FROM memory_versions WHERE memory_id = ?", (memory_id,)
        ).fetchone()
    assert detail is not None
    assert detail["content"] == "Deploy uses WAL mode"
    assert before_items[0][0] == content_hash("Deploy uses WAL mode")


def test_ingest_normalized_duplicate_returns_200_same_id_and_one_memory(
    client: TestClient, tmp_settings: Settings
) -> None:
    first = client.post("/v1/memory/ingest", json=payload())
    assert first.status_code == 201

    duplicate = client.post(
        "/v1/memory/ingest",
        json=payload(
            content="  deploy   USES wal mode ",
            idempotency_key="key-2",
            evidence_refs=["artifact-1"],
        ),
    )

    assert duplicate.status_code == 200
    assert duplicate.json() == {
        "memory_id": first.json()["memory_id"],
        "state": "CANDIDATE",
        "duplicate": True,
        "suggested_kind": None,
    }
    after = counts(tmp_settings)
    assert after["memory_items"] == 1
    assert after["memory_versions"] == 1
    assert after["memory_fts"] == 1
    assert after["memory_idempotency"] == 2
    assert after["memory_events"] == 1


def test_ingest_pydantic_validation_error_has_exact_shape_and_writes_nothing(
    client: TestClient, tmp_settings: Settings
) -> None:
    body = payload()
    del body["project_id"]

    response = client.post("/v1/memory/ingest", json=body)

    assert response.status_code == 422
    assert response.json() == {"detail": "body.project_id: Field required"}
    assert all(count == 0 for count in counts(tmp_settings).values())


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        (
            {"content": "my key is sk-abcdefghijklmnopqrstuvwx"},
            "content looks like a secret and cannot be ingested",
        ),
        (
            {"memory_type": "PERSONAL_GLOBAL_KNOWLEDGE", "project_id": "proj-1"},
            "PERSONAL_GLOBAL_KNOWLEDGE requires project_id='*'",
        ),
        ({"content": "   \t\n  "}, "content is empty after normalization"),
    ],
)
def test_ingest_domain_validation_errors_return_422_and_write_nothing(
    client: TestClient,
    tmp_settings: Settings,
    overrides: dict[str, object],
    message: str,
) -> None:
    response = client.post("/v1/memory/ingest", json=payload(**overrides))

    assert response.status_code == 422
    assert response.json() == {"detail": message}
    assert all(count == 0 for count in counts(tmp_settings).values())


def test_ingest_replay_after_promotion_returns_original_state(
    client: TestClient, tmp_settings: Settings
) -> None:
    first = client.post("/v1/memory/ingest", json=payload())
    assert first.status_code == 201
    memory_id = first.json()["memory_id"]
    with curator(tmp_settings) as service:
        service.promote(memory_id, actor="reviewer")
    before = counts(tmp_settings)

    replay = client.post("/v1/memory/ingest", json=payload())

    assert replay.status_code == 200
    assert replay.json() == {
        "memory_id": memory_id,
        "state": "CANDIDATE",
        "duplicate": True,
        "suggested_kind": None,
    }
    assert counts(tmp_settings) == before


def test_ingest_database_lock_returns_503_and_writes_nothing(tmp_path: Path) -> None:
    settings = Settings(
        database_path=tmp_path / "locked.db",
        sqlite_busy_timeout_ms=10,
    )
    app = create_app(settings)
    with TestClient(app, base_url="http://127.0.0.1") as test_client:
        created = test_client.post("/v1/memory/ingest", json=payload())
        assert created.status_code == 201
        before = counts(settings)

        with connection(settings) as holder:
            holder.execute("BEGIN IMMEDIATE")
            response = test_client.post(
                "/v1/memory/ingest",
                json=payload(
                    content="new content while the database is locked",
                    idempotency_key="key-locked",
                ),
            )

        assert response.status_code == 503
        assert response.json() == {"detail": "memory storage is busy; retry later"}
        assert response.headers["Retry-After"] == "1"
        assert counts(settings) == before


def test_rejected_ingest_leaves_existing_database_unchanged(
    client: TestClient, tmp_settings: Settings
) -> None:
    created = client.post("/v1/memory/ingest", json=payload())
    assert created.status_code == 201
    before = counts(tmp_settings)

    secret = client.post(
        "/v1/memory/ingest",
        json=payload(
            content="aws AKIAIOSFODNN7EXAMPLE leaked",
            idempotency_key="key-2",
        ),
    )
    invalid = client.post(
        "/v1/memory/ingest",
        json=payload(memory_type="UNKNOWN", idempotency_key="key-3"),
    )

    assert secret.status_code == 422
    assert invalid.status_code == 422
    assert counts(tmp_settings) == before
