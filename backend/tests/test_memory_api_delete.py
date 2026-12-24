"""HTTP tests for consent-gated physical deletion and retention boundaries (R-X3, R-X4)."""

from __future__ import annotations

import json
from collections.abc import Iterator
from datetime import datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from memory_api_support import connection, curator, payload
from mnemora.api import create_app
from mnemora.config.settings import Settings
from mnemora.curator.service import CuratorService
from mnemora.embeddings.cache_key import embedding_cache_key
from mnemora.embeddings.fake import FAKE_PROFILE, FakeEmbeddingProvider
from mnemora.embeddings.indexing import EmbeddingIndexService
from mnemora.embeddings.service import CachedEmbeddingService
from mnemora.infra.sqlite.embedding_cache import SqliteEmbeddingCacheRepository
from mnemora.infra.sqlite.embedding_vectors import SqliteEmbeddingVectorStore
from mnemora.infra.sqlite.memory_repository import SqliteMemoryVersionRepository
from mnemora.infra.sqlite.memory_uow import SqliteMemoryUnitOfWork
from mnemora.memory.authorization import issue_memory_write_capability

CAPABILITY = issue_memory_write_capability()
MEMORY_TABLES = (
    "memory_items",
    "memory_versions",
    "memory_sources",
    "memory_evidence",
    "memory_events",
    "memory_idempotency",
    "memory_fts",
)
PURGE_TABLES = (
    "memory_items",
    "memory_versions",
    "memory_sources",
    "memory_evidence",
    "memory_events",
    "memory_idempotency",
    "memory_operation_idempotency",
    "memory_approvals",
    "memory_fts",
    "embedding_vectors",
    "embedding_cache",
    "audit_events",
)


@pytest.fixture
def client(tmp_settings: Settings) -> Iterator[TestClient]:
    app = create_app(tmp_settings)
    with TestClient(app, base_url="http://127.0.0.1") as test_client:
        yield test_client


def _ingest(
    client: TestClient,
    *,
    content: str = "purge target unique content",
    key: str = "ingest-key-1",
    project_id: str = "proj-1",
) -> str:
    response = client.post(
        "/v1/memory/ingest",
        json=payload(content=content, idempotency_key=key, project_id=project_id),
    )
    assert response.status_code == 201, response.text
    return str(response.json()["memory_id"])


def _approve(
    client: TestClient,
    memory_id: str,
    *,
    actor: str = "consent-owner",
    reason: str = "user requested deletion",
    project_id: str = "proj-1",
):
    return client.post(
        f"/v1/memory/{memory_id}/approvals",
        params={"project_id": project_id},
        json={"actor": actor, "reason": reason},
    )


def _delete(
    client: TestClient,
    memory_id: str,
    *,
    approval_id: str,
    idempotency_key: str = "delete-key-1",
    project_id: str = "proj-1",
):
    return client.request(
        "DELETE",
        f"/v1/memory/{memory_id}",
        params={"project_id": project_id},
        json={"approval_id": approval_id, "idempotency_key": idempotency_key},
    )


def _table_counts(tmp_settings: Settings, tables: tuple[str, ...]) -> dict[str, int]:
    result: dict[str, int] = {}
    with connection(tmp_settings) as conn:
        for table in tables:
            row = conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()
            assert row is not None
            result[table] = int(row[0])
    return result


def _snapshot(tmp_settings: Settings) -> dict[str, list[tuple[object, ...]]]:
    snapshot: dict[str, list[tuple[object, ...]]] = {}
    with connection(tmp_settings) as conn:
        for table in PURGE_TABLES:
            rows = conn.execute(f"SELECT * FROM {table} ORDER BY rowid").fetchall()
            snapshot[table] = [tuple(row) for row in rows]
    return snapshot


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


def _index_memory(tmp_settings: Settings, memory_id: str, content: str) -> str:
    with connection(tmp_settings) as conn:
        version_id_row = conn.execute(
            "SELECT current_version_id FROM memory_items WHERE id = ?", (memory_id,)
        ).fetchone()
        assert version_id_row is not None
        version_id = str(version_id_row[0])
        version = SqliteMemoryVersionRepository(conn, capability=CAPABILITY).get(version_id)
        assert version is not None
        provider = FakeEmbeddingProvider()
        cache = SqliteEmbeddingCacheRepository(conn)
        service = CachedEmbeddingService(provider, cache)
        indexer = EmbeddingIndexService(service, SqliteEmbeddingVectorStore(conn))
        indexer.index_version(version)
        assert cache.get(embedding_cache_key(content, FAKE_PROFILE)) is not None
    return version_id


def test_delete_with_recorded_consent_purges_stores_and_audits_without_content(
    client: TestClient, tmp_settings: Settings
) -> None:
    secret_content = "purge target unique content"
    target = _ingest(client, content=secret_content, key="ingest-target")
    sibling = _ingest(client, content="unrelated keep content", key="ingest-sibling")
    target_version = _index_memory(tmp_settings, target, secret_content)
    before = _table_counts(tmp_settings, MEMORY_TABLES)
    assert before["memory_versions"] == 2
    assert before["memory_sources"] == 2
    assert before["memory_evidence"] == 2
    assert before["memory_fts"] == 2

    approval = _approve(
        client,
        target,
        actor=" consent-owner ",
        reason=" user requested deletion ",
    )
    assert approval.status_code == 201, approval.text
    approval_body = approval.json()
    assert set(approval_body) == {
        "approval_id",
        "audit_event_id",
        "memory_id",
        "tenant_id",
        "project_id",
        "operation",
        "actor",
        "reason",
        "approved_at",
    }
    assert approval_body["memory_id"] == target
    assert approval_body["tenant_id"] == "default"
    assert approval_body["project_id"] == "proj-1"
    assert approval_body["operation"] == "DELETE"
    assert approval_body["actor"] == "consent-owner"
    assert approval_body["reason"] == "user requested deletion"
    assert approval_body["approval_id"]
    assert approval_body["audit_event_id"]
    assert datetime.fromisoformat(approval_body["approved_at"]).tzinfo is not None
    with connection(tmp_settings) as conn:
        approval_row = conn.execute(
            "SELECT memory_id, operation, actor, reason, audit_event_id "
            "FROM memory_approvals WHERE id = ?",
            (approval_body["approval_id"],),
        ).fetchone()
    assert approval_row is not None
    assert tuple(approval_row) == (
        target,
        "DELETE",
        "consent-owner",
        "user requested deletion",
        approval_body["audit_event_id"],
    )

    deleted = _delete(
        client,
        target,
        approval_id=str(approval_body["approval_id"]),
        idempotency_key="delete-target-1",
    )

    assert deleted.status_code == 200, deleted.text
    assert deleted.json() == {
        "memory_id": target,
        "tenant_id": "default",
        "project_id": "proj-1",
        "state": "DELETED",
        "approval_id": approval_body["approval_id"],
    }
    assert client.get(f"/v1/memory/{target}", params={"project_id": "proj-1"}).status_code == 404
    assert client.get(f"/v1/memory/{sibling}", params={"project_id": "proj-1"}).status_code == 200
    search = client.get(
        "/v1/memory/search",
        params={"q": "purge target", "project_id": "proj-1", "states": ["DELETED"]},
    )
    assert search.status_code == 200
    assert search.json()["results"] == []

    with connection(tmp_settings) as conn:
        item = conn.execute(
            "SELECT state, current_version_id FROM memory_items WHERE id = ?", (target,)
        ).fetchone()
        assert item is not None
        assert tuple(item) == ("DELETED", None)
        for table in (
            "memory_versions",
            "memory_sources",
            "memory_evidence",
            "memory_fts",
            "embedding_vectors",
        ):
            row = conn.execute(
                f"SELECT COUNT(*) FROM {table} WHERE memory_id = ?"
                if table != "embedding_vectors"
                else "SELECT COUNT(*) FROM embedding_vectors WHERE memory_version_id = ?",
                (target if table != "embedding_vectors" else target_version,),
            ).fetchone()
            assert row is not None and int(row[0]) == 0, table
        cache_key = embedding_cache_key(secret_content, FAKE_PROFILE)
        assert SqliteEmbeddingCacheRepository(conn).get(cache_key) is None
        assert (
            conn.execute(
                "SELECT COUNT(*) FROM memory_versions WHERE memory_id = ?", (sibling,)
            ).fetchone()[0]
            == 1
        )
        assert (
            conn.execute(
                "SELECT COUNT(*) FROM memory_fts WHERE memory_id = ?", (sibling,)
            ).fetchone()[0]
            == 1
        )
        event_types = [
            str(row[0])
            for row in conn.execute(
                "SELECT event_type FROM memory_events WHERE memory_id = ? ORDER BY rowid",
                (target,),
            ).fetchall()
        ]
        assert event_types == ["MEMORY_CREATED", "MEMORY_DELETED"]

    audits = _audit_rows(tmp_settings)
    assert [row["action"] for row in audits] == ["memory.delete_approved", "memory.delete"]
    assert audits[0]["payload"] == {
        "memory_id": target,
        "approval_id": approval_body["approval_id"],
        "operation": "DELETE",
        "reason": "user requested deletion",
    }
    assert audits[1]["actor"] == "consent-owner"
    assert audits[1]["subject_type"] == "memory"
    assert audits[1]["subject_id"] == target
    assert audits[1]["payload"] == {
        "memory_id": target,
        "approval_id": approval_body["approval_id"],
        "from_state": "CANDIDATE",
        "to_state": "DELETED",
        "reason": "user requested deletion",
        "purged": {
            "memory_versions": 1,
            "memory_sources": 1,
            "memory_evidence": 1,
            "memory_fts": 1,
            "embedding_vectors": 1,
            "embedding_cache": 1,
        },
    }
    serialized = json.dumps(audits)
    assert secret_content not in serialized
    assert "unrelated keep content" not in serialized


def test_delete_requires_recorded_consent_and_rejected_input_changes_nothing(
    client: TestClient, tmp_settings: Settings
) -> None:
    target = _ingest(client, content="consent target content", key="ingest-consent")
    other = _ingest(client, content="other memory content", key="ingest-other")
    other_approval = _approve(client, other)
    assert other_approval.status_code == 201, other_approval.text
    other_approval_id = str(other_approval.json()["approval_id"])
    before = _snapshot(tmp_settings)

    missing_approval = client.request(
        "DELETE",
        f"/v1/memory/{target}",
        params={"project_id": "proj-1"},
        json={"idempotency_key": "delete-key"},
    )
    assert missing_approval.status_code == 422
    assert missing_approval.json() == {"detail": "body.approval_id: Field required"}

    missing_key = client.request(
        "DELETE",
        f"/v1/memory/{target}",
        params={"project_id": "proj-1"},
        json={"approval_id": other_approval_id},
    )
    assert missing_key.status_code == 422
    assert missing_key.json() == {"detail": "body.idempotency_key: Field required"}

    blank_approval = client.request(
        "DELETE",
        f"/v1/memory/{target}",
        params={"project_id": "proj-1"},
        json={"approval_id": "   ", "idempotency_key": "delete-key"},
    )
    assert blank_approval.status_code == 422
    assert blank_approval.json() == {
        "detail": "body.approval_id: String should have at least 1 character"
    }

    unknown_approval = _delete(
        client,
        target,
        approval_id="missing-approval",
        idempotency_key="delete-key-unknown",
    )
    assert unknown_approval.status_code == 403
    assert unknown_approval.json() == {"detail": "delete consent required"}

    cross_memory_approval = _delete(
        client,
        target,
        approval_id=other_approval_id,
        idempotency_key="delete-key-cross",
    )
    assert cross_memory_approval.status_code == 403
    assert cross_memory_approval.json() == {"detail": "delete consent required"}

    extra_field = client.request(
        "DELETE",
        f"/v1/memory/{target}",
        params={"project_id": "proj-1"},
        json={
            "approval_id": other_approval_id,
            "idempotency_key": "delete-key-extra",
            "state": "DELETED",
        },
    )
    assert extra_field.status_code == 422
    assert extra_field.json() == {"detail": "body.state: Extra inputs are not permitted"}

    assert _snapshot(tmp_settings) == before
    detail = client.get(f"/v1/memory/{target}", params={"project_id": "proj-1"})
    assert detail.status_code == 200
    assert detail.json()["state"] == "CANDIDATE"
    assert detail.json()["content"] == "consent target content"


def test_approval_route_validates_input_scope_and_rejected_calls_write_nothing(
    client: TestClient, tmp_settings: Settings
) -> None:
    memory_id = _ingest(client, content="approval target content", key="ingest-approval")
    before = _snapshot(tmp_settings)

    missing_reason = client.post(
        f"/v1/memory/{memory_id}/approvals",
        params={"project_id": "proj-1"},
        json={"actor": "approver"},
    )
    assert missing_reason.status_code == 422
    assert missing_reason.json() == {"detail": "body.reason: Field required"}

    blank_actor = client.post(
        f"/v1/memory/{memory_id}/approvals",
        params={"project_id": "proj-1"},
        json={"actor": "  ", "reason": "r"},
    )
    assert blank_actor.status_code == 422
    assert blank_actor.json() == {"detail": "body.actor: String should have at least 1 character"}

    unknown = _approve(client, "missing-memory")
    assert unknown.status_code == 404
    assert unknown.json() == {"detail": "memory not found"}

    wrong_project = _approve(client, memory_id, project_id="proj-2")
    assert wrong_project.status_code == 404
    assert wrong_project.json() == {"detail": "memory not found"}

    foreign_tenant = client.post(
        f"/v1/memory/{memory_id}/approvals",
        params={"project_id": "proj-1", "tenant_id": "tenant-b"},
        json={"actor": "approver", "reason": "r"},
    )
    assert foreign_tenant.status_code == 403
    assert foreign_tenant.json() == {"detail": "tenant not allowed"}

    assert _snapshot(tmp_settings) == before


def test_delete_is_idempotent_and_replays_without_changing_state(
    client: TestClient, tmp_settings: Settings
) -> None:
    target = _ingest(client, content="idempotent delete target", key="ingest-idem")
    approval = _approve(client, target)
    assert approval.status_code == 201
    approval_id = str(approval.json()["approval_id"])
    first = _delete(client, target, approval_id=approval_id, idempotency_key="delete-idem")
    assert first.status_code == 200, first.text
    after_first = _snapshot(tmp_settings)

    replay = _delete(client, target, approval_id=approval_id, idempotency_key="delete-idem")

    assert replay.status_code == 200, replay.text
    assert replay.json() == first.json()
    assert _snapshot(tmp_settings) == after_first

    second_memory = _ingest(client, content="other idempotent target", key="ingest-idem-second")
    second_approval = _approve(client, second_memory)
    assert second_approval.status_code == 201
    before_conflict = _snapshot(tmp_settings)
    conflict = _delete(
        client,
        second_memory,
        approval_id=str(second_approval.json()["approval_id"]),
        idempotency_key="delete-idem",
    )
    assert conflict.status_code == 409
    assert conflict.json() == {"detail": "idempotency key already used for a different request"}
    detail = client.get(f"/v1/memory/{second_memory}", params={"project_id": "proj-1"})
    assert detail.status_code == 200
    assert detail.json()["state"] == "CANDIDATE"
    assert _snapshot(tmp_settings) == before_conflict

    new_key = _delete(client, target, approval_id=approval_id, idempotency_key="delete-new")
    assert new_key.status_code == 409
    assert new_key.json() == {"detail": "cannot transition memory from DELETED to DELETED"}
    assert _snapshot(tmp_settings) == before_conflict


def test_delete_unknown_scope_and_already_deleted_are_rejected(
    client: TestClient, tmp_settings: Settings
) -> None:
    memory_id = _ingest(client, content="scope delete target", key="ingest-scope")
    approval = _approve(client, memory_id)
    assert approval.status_code == 201
    approval_id = str(approval.json()["approval_id"])

    missing = _delete(
        client,
        "missing-memory",
        approval_id=approval_id,
        idempotency_key="delete-missing",
    )
    assert missing.status_code == 404
    assert missing.json() == {"detail": "memory not found"}

    wrong_project = _delete(
        client,
        memory_id,
        approval_id=approval_id,
        idempotency_key="delete-wrong-project",
        project_id="proj-2",
    )
    assert wrong_project.status_code == 404
    assert wrong_project.json() == {"detail": "memory not found"}

    foreign_tenant = client.request(
        "DELETE",
        f"/v1/memory/{memory_id}",
        params={"project_id": "proj-1", "tenant_id": "tenant-b"},
        json={"approval_id": approval_id, "idempotency_key": "delete-foreign"},
    )
    assert foreign_tenant.status_code == 403
    assert foreign_tenant.json() == {"detail": "tenant not allowed"}

    deleted = _delete(client, memory_id, approval_id=approval_id, idempotency_key="delete-first")
    assert deleted.status_code == 200
    approval_after_delete = _approve(client, memory_id)
    assert approval_after_delete.status_code == 409
    assert approval_after_delete.json() == {
        "detail": "cannot transition memory from DELETED to DELETED"
    }


def test_reappearance_after_http_delete_creates_new_memory(
    client: TestClient, tmp_settings: Settings
) -> None:
    first = _ingest(client, content="reappearing content", key="ingest-first")
    approval = _approve(client, first)
    assert approval.status_code == 201
    deleted = _delete(
        client,
        first,
        approval_id=str(approval.json()["approval_id"]),
        idempotency_key="delete-first",
    )
    assert deleted.status_code == 200

    second = client.post(
        "/v1/memory/ingest",
        json=payload(content="reappearing content", idempotency_key="ingest-second"),
    )

    assert second.status_code == 201, second.text
    body = second.json()
    assert body["memory_id"] != first
    assert body["state"] == "CANDIDATE"
    assert body["duplicate"] is False
    detail = client.get(f"/v1/memory/{body['memory_id']}", params={"project_id": "proj-1"})
    assert detail.status_code == 200
    assert detail.json()["content"] == "reappearing content"
    old_detail = client.get(f"/v1/memory/{first}", params={"project_id": "proj-1"})
    assert old_detail.status_code == 404
    with connection(tmp_settings) as conn:
        states = {
            str(row["id"]): str(row["state"])
            for row in conn.execute("SELECT id, state FROM memory_items").fetchall()
        }
    assert states == {first: "DELETED", str(body["memory_id"]): "CANDIDATE"}


def test_delete_route_requires_bearer_token_when_configured(tmp_path: Path) -> None:
    settings = Settings(
        database_path=tmp_path / "delete-auth.db",
        sqlite_busy_timeout_ms=1000,
        api_token="fixture-api-token",
    )
    app = create_app(settings)
    headers = {"Authorization": "Bearer fixture-api-token"}
    with TestClient(app, base_url="http://127.0.0.1") as client:
        created = client.post("/v1/memory/ingest", json=payload(), headers=headers)
        assert created.status_code == 201, created.text
        memory_id = created.json()["memory_id"]
        approval = client.post(
            f"/v1/memory/{memory_id}/approvals",
            params={"project_id": "proj-1"},
            json={"actor": "approver", "reason": "consent"},
            headers=headers,
        )
        assert approval.status_code == 201, approval.text

        unauthorized_approval = client.post(
            f"/v1/memory/{memory_id}/approvals",
            params={"project_id": "proj-1"},
            json={"actor": "approver", "reason": "consent"},
        )
        assert unauthorized_approval.status_code == 401
        unauthorized_delete = client.request(
            "DELETE",
            f"/v1/memory/{memory_id}",
            params={"project_id": "proj-1"},
            json={
                "approval_id": approval.json()["approval_id"],
                "idempotency_key": "delete-auth",
            },
        )
        assert unauthorized_delete.status_code == 401


def test_delete_rolls_back_all_purged_rows_when_audit_append_fails(
    client: TestClient, tmp_settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    from mnemora.infra.sqlite.audit_events import SqliteAuditEventRepository

    memory_id = _ingest(client, content="rollback purge content", key="ingest-rollback")
    _index_memory(tmp_settings, memory_id, "rollback purge content")
    approval = _approve(client, memory_id)
    assert approval.status_code == 201
    approval_id = str(approval.json()["approval_id"])
    before = _snapshot(tmp_settings)

    def fail_append(self: object, event: object) -> None:
        raise RuntimeError("audit unavailable")

    monkeypatch.setattr(SqliteAuditEventRepository, "append", fail_append)
    with connection(tmp_settings) as conn:
        service = CuratorService(SqliteMemoryUnitOfWork(conn))
        with pytest.raises(RuntimeError, match="audit unavailable"):
            service.delete(
                memory_id,
                approval_id=approval_id,
                idempotency_key="delete-rollback",
            )

    assert _snapshot(tmp_settings) == before


def test_curator_service_delete_requires_approval(
    tmp_settings: Settings,
) -> None:
    app = create_app(tmp_settings)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        memory_id = _ingest(client, content="service consent target", key="ingest-service")
    with curator(tmp_settings) as service:
        from mnemora.memory.errors import MemoryConsentRequiredError

        with pytest.raises(MemoryConsentRequiredError):
            service.delete(memory_id, approval_id="missing-approval")
        assert _table_counts(tmp_settings, MEMORY_TABLES)["memory_versions"] == 1
