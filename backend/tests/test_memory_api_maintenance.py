"""HTTP and audit tests for Curator maintenance operations (R-B6, R-F3)."""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from memory_api_support import connection, curator, payload
from mnemora.api import create_app
from mnemora.config.settings import Settings
from mnemora.infra.sqlite.audit_events import SqliteAuditEventRepository


@pytest.fixture
def client(tmp_settings: Settings) -> Iterator[TestClient]:
    app = create_app(tmp_settings)
    with TestClient(app, base_url="http://127.0.0.1") as test_client:
        yield test_client


def _ingest(
    client: TestClient,
    *,
    content: str = "deploy uses wal mode",
    key: str = "key-1",
    project_id: str = "proj-1",
) -> str:
    response = client.post(
        "/v1/memory/ingest",
        json=payload(content=content, idempotency_key=key, project_id=project_id),
    )
    assert response.status_code == 201, response.text
    return str(response.json()["memory_id"])


def _body(
    *,
    actor: str = "reviewer",
    reason: str = "evidence reviewed",
    evidence_ref: str | None = "artifact-1",
    idempotency_key: str = "maintenance-key-1",
) -> dict[str, object]:
    body: dict[str, object] = {
        "actor": actor,
        "reason": reason,
        "idempotency_key": idempotency_key,
    }
    if evidence_ref is not None:
        body["evidence_ref"] = evidence_ref
    return body


def _audit_rows(tmp_settings: Settings) -> list[dict[str, object]]:
    with connection(tmp_settings) as conn:
        rows = conn.execute(
            "SELECT actor, action, subject_type, subject_id, payload FROM audit_events "
            "ORDER BY created_at, id"
        ).fetchall()
    return [
        {
            "actor": str(row["actor"]),
            "action": str(row["action"]),
            "subject_type": str(row["subject_type"]),
            "subject_id": str(row["subject_id"]),
            "payload": json.loads(str(row["payload"])),
        }
        for row in rows
    ]


def _state(tmp_settings: Settings, memory_id: str) -> str:
    with connection(tmp_settings) as conn:
        row = conn.execute("SELECT state FROM memory_items WHERE id = ?", (memory_id,)).fetchone()
    assert row is not None
    return str(row["state"])


def _event_count(tmp_settings: Settings) -> int:
    with connection(tmp_settings) as conn:
        row = conn.execute("SELECT COUNT(*) FROM memory_events").fetchone()
    assert row is not None
    return int(row[0])


def test_maintenance_routes_transition_and_write_audit_events(
    client: TestClient, tmp_settings: Settings
) -> None:
    memory_id = _ingest(client)

    promoted = client.post(
        f"/v1/memory/{memory_id}/promote",
        params={"project_id": "proj-1"},
        json=_body(reason="promotion evidence", idempotency_key="key-promote"),
    )
    assert promoted.status_code == 200, promoted.text
    assert promoted.json() == {
        "memory_id": memory_id,
        "tenant_id": "default",
        "project_id": "proj-1",
        "state": "ACTIVE",
    }
    detail = client.get(f"/v1/memory/{memory_id}", params={"project_id": "proj-1"})
    assert detail.status_code == 200
    assert detail.json()["state"] == "ACTIVE"

    uncertain = client.post(
        f"/v1/memory/{memory_id}/mark-uncertain",
        params={"project_id": "proj-1"},
        json=_body(reason="contradiction pending", idempotency_key="key-uncertain"),
    )
    assert uncertain.status_code == 200, uncertain.text
    assert uncertain.json()["state"] == "UNCERTAIN"
    assert _state(tmp_settings, memory_id) == "UNCERTAIN"

    deprecated = client.post(
        f"/v1/memory/{memory_id}/deprecate",
        params={"project_id": "proj-1"},
        json=_body(
            reason="superseded",
            evidence_ref="artifact-2",
            idempotency_key="key-deprecate",
        ),
    )
    assert deprecated.status_code == 200, deprecated.text
    assert deprecated.json()["state"] == "DEPRECATED"
    assert _state(tmp_settings, memory_id) == "DEPRECATED"

    rows = _audit_rows(tmp_settings)
    assert [row["action"] for row in rows] == [
        "memory.promote",
        "memory.mark_uncertain",
        "memory.deprecate",
    ]
    assert all(row["actor"] == "reviewer" for row in rows)
    assert all(row["subject_type"] == "memory" for row in rows)
    assert all(row["subject_id"] == memory_id for row in rows)
    assert [row["payload"] for row in rows] == [
        {
            "memory_id": memory_id,
            "from_state": "CANDIDATE",
            "to_state": "ACTIVE",
            "reason": "promotion evidence",
            "evidence_ref": "artifact-1",
        },
        {
            "memory_id": memory_id,
            "from_state": "ACTIVE",
            "to_state": "UNCERTAIN",
            "reason": "contradiction pending",
            "evidence_ref": "artifact-1",
        },
        {
            "memory_id": memory_id,
            "from_state": "UNCERTAIN",
            "to_state": "DEPRECATED",
            "reason": "superseded",
            "evidence_ref": "artifact-2",
        },
    ]
    serialized = json.dumps(rows)
    assert "deploy uses wal mode" not in serialized


def test_maintenance_invalid_transition_returns_409_and_writes_nothing(
    client: TestClient, tmp_settings: Settings
) -> None:
    memory_id = _ingest(client)
    deprecated = client.post(
        f"/v1/memory/{memory_id}/deprecate",
        params={"project_id": "proj-1"},
        json=_body(idempotency_key="key-deprecate"),
    )
    assert deprecated.status_code == 200
    before_audit = _audit_rows(tmp_settings)

    response = client.post(
        f"/v1/memory/{memory_id}/promote",
        params={"project_id": "proj-1"},
        json=_body(idempotency_key="key-promote"),
    )

    assert response.status_code == 409
    assert response.json() == {"detail": "cannot transition memory from DEPRECATED to ACTIVE"}
    assert _state(tmp_settings, memory_id) == "DEPRECATED"
    assert _audit_rows(tmp_settings) == before_audit


def test_maintenance_on_deleted_memory_returns_409_and_never_revives(
    client: TestClient, tmp_settings: Settings
) -> None:
    memory_id = _ingest(client)
    with curator(tmp_settings) as service:
        approval = service.record_delete_approval(
            memory_id, actor="reviewer", reason="test cleanup"
        )
        service.delete(memory_id, approval_id=approval.id)

    before_audit = _audit_rows(tmp_settings)
    for action in ("promote", "mark-uncertain", "deprecate"):
        response = client.post(
            f"/v1/memory/{memory_id}/{action}",
            params={"project_id": "proj-1"},
            json=_body(),
        )
        assert response.status_code == 409
        assert response.json()["detail"].startswith("cannot transition memory from DELETED")
    assert _state(tmp_settings, memory_id) == "DELETED"
    assert _audit_rows(tmp_settings) == before_audit


def test_maintenance_missing_and_cross_scope_memory_returns_404_or_403(
    client: TestClient, tmp_settings: Settings
) -> None:
    memory_id = _ingest(client)

    missing = client.post(
        "/v1/memory/missing-memory/promote",
        params={"project_id": "proj-1"},
        json=_body(),
    )
    assert missing.status_code == 404
    assert missing.json() == {"detail": "memory not found"}

    other_project = client.post(
        f"/v1/memory/{memory_id}/promote",
        params={"project_id": "proj-2"},
        json=_body(),
    )
    assert other_project.status_code == 404
    assert other_project.json() == {"detail": "memory not found"}

    foreign_tenant = client.post(
        f"/v1/memory/{memory_id}/promote",
        params={"project_id": "proj-1", "tenant_id": "tenant-b"},
        json=_body(),
    )
    assert foreign_tenant.status_code == 403
    assert foreign_tenant.json() == {"detail": "tenant not allowed"}

    assert _state(tmp_settings, memory_id) == "CANDIDATE"
    assert _audit_rows(tmp_settings) == []


@pytest.mark.parametrize(
    ("body", "detail"),
    [
        ({"reason": "r", "idempotency_key": "k"}, "body.actor: Field required"),
        ({"actor": "a", "idempotency_key": "k"}, "body.reason: Field required"),
        (
            {"actor": "a", "reason": "r"},
            "body.idempotency_key: Field required",
        ),
        (
            {"actor": "", "reason": "r", "idempotency_key": "k"},
            "body.actor: String should have at least 1 character",
        ),
        (
            {"actor": "   ", "reason": "r", "idempotency_key": "k"},
            "body.actor: String should have at least 1 character",
        ),
        (
            {"actor": "\t\n", "reason": "r", "idempotency_key": "k"},
            "body.actor: String should have at least 1 character",
        ),
        (
            {"actor": "a", "reason": "", "idempotency_key": "k"},
            "body.reason: String should have at least 1 character",
        ),
        (
            {"actor": "a", "reason": "   ", "idempotency_key": "k"},
            "body.reason: String should have at least 1 character",
        ),
        (
            {"actor": "a", "reason": "\t\n", "idempotency_key": "k"},
            "body.reason: String should have at least 1 character",
        ),
        (
            {"actor": "a", "reason": "r", "idempotency_key": "   "},
            "body.idempotency_key: String should have at least 1 character",
        ),
        (
            {"actor": "a", "reason": "r", "idempotency_key": "k", "evidence_ref": ""},
            "body.evidence_ref: String should have at least 1 character",
        ),
        (
            {"actor": "a", "reason": "r", "idempotency_key": "k", "evidence_ref": "   "},
            "body.evidence_ref: String should have at least 1 character",
        ),
        (
            {"actor": "a", "reason": "r", "idempotency_key": "k", "evidence_ref": "\t\n"},
            "body.evidence_ref: String should have at least 1 character",
        ),
        (
            {"actor": "a", "reason": "r", "idempotency_key": "k", "state": "DELETED"},
            "body.state: Extra inputs are not permitted",
        ),
    ],
)
def test_maintenance_request_validation_has_exact_error_shape_and_writes_nothing(
    client: TestClient,
    tmp_settings: Settings,
    body: dict[str, object],
    detail: str,
) -> None:
    memory_id = _ingest(client)
    events_before = _event_count(tmp_settings)

    response = client.post(
        f"/v1/memory/{memory_id}/promote",
        params={"project_id": "proj-1"},
        json=body,
    )

    assert response.status_code == 422
    assert response.json() == {"detail": detail}
    assert _state(tmp_settings, memory_id) == "CANDIDATE"
    assert _event_count(tmp_settings) == events_before
    assert _audit_rows(tmp_settings) == []


def test_maintenance_trims_surrounding_whitespace_before_storage(
    client: TestClient, tmp_settings: Settings
) -> None:
    memory_id = _ingest(client)

    response = client.post(
        f"/v1/memory/{memory_id}/promote",
        params={"project_id": "proj-1"},
        json=_body(
            actor="  reviewer \t",
            reason="\n evidence reviewed  ",
            evidence_ref="  artifact-1  ",
            idempotency_key="  key-trim  ",
        ),
    )

    assert response.status_code == 200, response.text
    rows = _audit_rows(tmp_settings)
    assert len(rows) == 1
    assert rows[0]["actor"] == "reviewer"
    assert rows[0]["payload"] == {
        "memory_id": memory_id,
        "from_state": "CANDIDATE",
        "to_state": "ACTIVE",
        "reason": "evidence reviewed",
        "evidence_ref": "artifact-1",
    }
    with connection(tmp_settings) as conn:
        stored_key = conn.execute(
            "SELECT idempotency_key, operation FROM memory_operation_idempotency "
            "WHERE memory_id = ?",
            (memory_id,),
        ).fetchone()
        assert stored_key is not None
        assert tuple(stored_key) == ("key-trim", "promote")
        event = conn.execute(
            "SELECT actor, evidence_refs, payload FROM memory_events "
            "WHERE memory_id = ? AND event_type = 'MEMORY_PROMOTED'",
            (memory_id,),
        ).fetchone()
    assert event is not None
    assert str(event["actor"]) == "reviewer"
    assert json.loads(str(event["evidence_refs"])) == ["artifact-1"]
    assert json.loads(str(event["payload"])) == {
        "from_state": "CANDIDATE",
        "to_state": "ACTIVE",
        "reason": "evidence reviewed",
        "evidence_ref": "artifact-1",
    }


def test_maintenance_routes_require_project_and_bearer_token_when_configured(
    tmp_path: Path,
) -> None:
    settings = Settings(
        database_path=tmp_path / "auth.db",
        sqlite_busy_timeout_ms=1000,
        api_token="fixture-api-token",
    )
    app = create_app(settings)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        created = client.post(
            "/v1/memory/ingest",
            json=payload(),
            headers={"Authorization": "Bearer fixture-api-token"},
        )
        assert created.status_code == 201, created.text
        memory_id = created.json()["memory_id"]

        unauthorized = client.post(
            f"/v1/memory/{memory_id}/promote",
            params={"project_id": "proj-1"},
            json=_body(),
        )
        assert unauthorized.status_code == 401
        assert unauthorized.json() == {"detail": "authentication required"}

        missing_project = client.post(
            f"/v1/memory/{memory_id}/promote",
            json=_body(),
            headers={"Authorization": "Bearer fixture-api-token"},
        )
        assert missing_project.status_code == 422
        assert missing_project.json() == {"detail": "query.project_id: Field required"}


def test_openapi_exposes_consent_approval_and_delete_routes() -> None:
    from mnemora.contracts.export import build_openapi_document

    paths = build_openapi_document()["paths"]
    assert "delete" in paths["/v1/memory/{memory_id}"]
    assert "post" in paths["/v1/memory/{memory_id}/approvals"]


def test_promote_rolls_back_state_when_audit_append_fails(
    client: TestClient, tmp_settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    memory_id = _ingest(client)
    with connection(tmp_settings) as conn:
        curator_service = curator_from_connection(conn)

        def fail_append(self: object, event: object) -> None:
            raise RuntimeError("audit unavailable")

        monkeypatch.setattr(SqliteAuditEventRepository, "append", fail_append)
        with pytest.raises(RuntimeError, match="audit unavailable"):
            curator_service.promote(
                memory_id,
                actor="reviewer",
                reason="audit failure rollback",
                evidence_ref="artifact-1",
                tenant_id="default",
                project_id="proj-1",
            )

    assert _state(tmp_settings, memory_id) == "CANDIDATE"
    assert _audit_rows(tmp_settings) == []


def curator_from_connection(conn: object) -> object:
    from mnemora.curator.service import CuratorService
    from mnemora.infra.sqlite.memory_uow import SqliteMemoryUnitOfWork

    return CuratorService(SqliteMemoryUnitOfWork(conn))  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("action", "expected_state"),
    [
        ("promote", "ACTIVE"),
        ("mark-uncertain", "UNCERTAIN"),
        ("deprecate", "DEPRECATED"),
    ],
)
def test_maintenance_retry_with_same_idempotency_key_replays_without_409(
    client: TestClient,
    tmp_settings: Settings,
    action: str,
    expected_state: str,
) -> None:
    memory_id = _ingest(client, content=f"idempotent {action} content", key=f"ingest-{action}")
    body = _body(
        reason=f"reason for {action}",
        idempotency_key=f"maintenance-{action}",
    )
    first = client.post(
        f"/v1/memory/{memory_id}/{action}",
        params={"project_id": "proj-1"},
        json=body,
    )
    assert first.status_code == 200, first.text
    assert first.json()["state"] == expected_state
    with connection(tmp_settings) as conn:
        before_events = int(conn.execute("SELECT COUNT(*) FROM memory_events").fetchone()[0])
        before_audit = int(conn.execute("SELECT COUNT(*) FROM audit_events").fetchone()[0])
        before_idem = int(
            conn.execute("SELECT COUNT(*) FROM memory_operation_idempotency").fetchone()[0]
        )

    replay = client.post(
        f"/v1/memory/{memory_id}/{action}",
        params={"project_id": "proj-1"},
        json=body,
    )

    assert replay.status_code == 200, replay.text
    assert replay.json() == first.json()
    with connection(tmp_settings) as conn:
        assert int(conn.execute("SELECT COUNT(*) FROM memory_events").fetchone()[0]) == (
            before_events
        )
        assert int(conn.execute("SELECT COUNT(*) FROM audit_events").fetchone()[0]) == (
            before_audit
        )
        assert (
            int(conn.execute("SELECT COUNT(*) FROM memory_operation_idempotency").fetchone()[0])
            == before_idem
        )


def test_maintenance_idempotency_key_conflict_writes_nothing(
    client: TestClient, tmp_settings: Settings
) -> None:
    first_id = _ingest(client, content="conflict memory one", key="ingest-conflict-1")
    second_id = _ingest(client, content="conflict memory two", key="ingest-conflict-2")
    promoted = client.post(
        f"/v1/memory/{first_id}/promote",
        params={"project_id": "proj-1"},
        json=_body(reason="promote first", idempotency_key="shared-maintenance-key"),
    )
    assert promoted.status_code == 200, promoted.text
    with connection(tmp_settings) as conn:
        before_events = int(conn.execute("SELECT COUNT(*) FROM memory_events").fetchone()[0])
        before_audit = int(conn.execute("SELECT COUNT(*) FROM audit_events").fetchone()[0])
        before_idem = int(
            conn.execute("SELECT COUNT(*) FROM memory_operation_idempotency").fetchone()[0]
        )

    other_operation = client.post(
        f"/v1/memory/{first_id}/mark-uncertain",
        params={"project_id": "proj-1"},
        json=_body(reason="different operation", idempotency_key="shared-maintenance-key"),
    )
    other_memory = client.post(
        f"/v1/memory/{second_id}/promote",
        params={"project_id": "proj-1"},
        json=_body(reason="different memory", idempotency_key="shared-maintenance-key"),
    )

    for response in (other_operation, other_memory):
        assert response.status_code == 409
        assert response.json() == {"detail": "idempotency key already used for a different request"}
    assert _state(tmp_settings, first_id) == "ACTIVE"
    assert _state(tmp_settings, second_id) == "CANDIDATE"
    with connection(tmp_settings) as conn:
        assert int(conn.execute("SELECT COUNT(*) FROM memory_events").fetchone()[0]) == (
            before_events
        )
        assert int(conn.execute("SELECT COUNT(*) FROM audit_events").fetchone()[0]) == (
            before_audit
        )
        assert (
            int(conn.execute("SELECT COUNT(*) FROM memory_operation_idempotency").fetchone()[0])
            == before_idem
        )
