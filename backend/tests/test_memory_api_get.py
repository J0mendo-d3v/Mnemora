"""HTTP tests for `GET /v1/memory/{memory_id}` (S7, D7)."""

from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from memory_api_support import curator, delete_with_consent, payload
from mnemora.api import create_app
from mnemora.config.settings import Settings


@pytest.fixture
def client(tmp_settings: Settings) -> Iterator[TestClient]:
    app = create_app(tmp_settings)
    with TestClient(app, base_url="http://127.0.0.1") as test_client:
        yield test_client


def test_get_memory_returns_hydrated_current_version(
    client: TestClient,
) -> None:
    created = client.post("/v1/memory/ingest", json=payload())
    memory_id = created.json()["memory_id"]

    response = client.get(
        f"/v1/memory/{memory_id}",
        params={"tenant_id": "default", "project_id": "proj-1"},
    )

    assert response.status_code == 200
    body = response.json()
    assert set(body) == {
        "memory_id",
        "tenant_id",
        "project_id",
        "memory_type",
        "state",
        "confidence",
        "content",
        "version_id",
        "version_number",
    }
    assert body["memory_id"] == memory_id
    assert body["tenant_id"] == "default"
    assert body["project_id"] == "proj-1"
    assert body["memory_type"] == "PROJECT_MEMORY"
    assert body["state"] == "CANDIDATE"
    assert body["confidence"] == "HIGH"
    assert body["content"] == "Deploy uses WAL mode"
    assert body["version_number"] == 1
    assert body["version_id"]


def test_memory_content_round_trip_preserves_original_text(client: TestClient) -> None:
    content = (
        "# Deploy notes for Straße\n"
        "Use `getUserById(ID)` from src/Api/UserRepo.ts:\n"
        "\n"
        "def F(x):\n"
        "    if x:\n"
        "        return Path('/var/lib/Mnemora/Data')"
    )
    created = client.post(
        "/v1/memory/ingest",
        json=payload(content=content, idempotency_key="round-trip-key"),
    )
    assert created.status_code == 201, created.text
    memory_id = created.json()["memory_id"]

    promoted = client.post(
        f"/v1/memory/{memory_id}/promote",
        params={"project_id": "proj-1"},
        json={
            "actor": "reviewer",
            "reason": "round trip review",
            "idempotency_key": "round-trip-promote",
        },
    )
    assert promoted.status_code == 200, promoted.text

    detail = client.get(
        f"/v1/memory/{memory_id}",
        params={"tenant_id": "default", "project_id": "proj-1"},
    )
    assert detail.status_code == 200
    assert detail.json()["content"] == content

    search = client.get(
        "/v1/memory/search",
        params={"q": "UserRepo", "project_id": "proj-1"},
    )
    assert search.status_code == 200
    results = search.json()["results"]
    assert [item["memory_id"] for item in results] == [memory_id]
    assert results[0]["content"] == content


def test_get_missing_memory_returns_exact_404(client: TestClient) -> None:
    response = client.get(
        "/v1/memory/missing-memory",
        params={"tenant_id": "default", "project_id": "proj-1"},
    )

    assert response.status_code == 404
    assert response.json() == {"detail": "memory not found"}


def test_get_deleted_memory_returns_404(client: TestClient, tmp_settings: Settings) -> None:
    created = client.post("/v1/memory/ingest", json=payload())
    memory_id = created.json()["memory_id"]
    with curator(tmp_settings) as service:
        delete_with_consent(service, memory_id)

    response = client.get(
        f"/v1/memory/{memory_id}",
        params={"tenant_id": "default", "project_id": "proj-1"},
    )

    assert response.status_code == 404
    assert response.json() == {"detail": "memory not found"}


@pytest.mark.parametrize(
    ("params", "status", "detail"),
    [
        ({"tenant_id": "tenant-b", "project_id": "proj-1"}, 403, "tenant not allowed"),
        ({"tenant_id": "default", "project_id": "proj-2"}, 404, "memory not found"),
        ({"tenant_id": "tenant-b", "project_id": "proj-2"}, 403, "tenant not allowed"),
    ],
)
def test_get_memory_is_isolated_by_tenant_and_project(
    client: TestClient, params: dict[str, str], status: int, detail: str
) -> None:
    created = client.post("/v1/memory/ingest", json=payload())
    memory_id = created.json()["memory_id"]

    response = client.get(f"/v1/memory/{memory_id}", params=params)

    assert response.status_code == status
    assert response.json() == {"detail": detail}


def test_get_memory_defaults_tenant_and_requires_project(client: TestClient) -> None:
    created = client.post("/v1/memory/ingest", json=payload())
    memory_id = created.json()["memory_id"]

    omitted_tenant = client.get(f"/v1/memory/{memory_id}", params={"project_id": "proj-1"})
    assert omitted_tenant.status_code == 200, omitted_tenant.text
    assert omitted_tenant.json()["tenant_id"] == "default"

    missing_project = client.get(f"/v1/memory/{memory_id}", params={"tenant_id": "default"})
    assert missing_project.status_code == 422
    assert missing_project.json() == {"detail": "query.project_id: Field required"}


def test_get_memory_tenant_is_optional_and_foreign_tenant_is_403(client: TestClient) -> None:
    created = client.post("/v1/memory/ingest", json=payload())
    memory_id = created.json()["memory_id"]

    omitted = client.get(f"/v1/memory/{memory_id}", params={"project_id": "proj-1"})
    assert omitted.status_code == 200, omitted.text
    assert omitted.json()["tenant_id"] == "default"

    foreign = client.get(
        f"/v1/memory/{memory_id}",
        params={"project_id": "proj-1", "tenant_id": "other"},
    )
    assert foreign.status_code == 403
    assert foreign.json() == {"detail": "tenant not allowed"}
