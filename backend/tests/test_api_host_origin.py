"""Host and Origin validation tests for the HTTP API (S3, A2)."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from code_api_support import (
    CODE_TABLES,
    project_payload,
    register_and_index,
    table_snapshot,
    write_clean_project,
)
from memory_api_support import counts
from memory_api_support import payload as memory_payload
from mnemora.api import create_app
from mnemora.config.settings import Settings


def _client(settings: Settings) -> Iterator[TestClient]:
    app = create_app(settings)
    with TestClient(app, base_url="http://127.0.0.1") as test_client:
        yield test_client


@pytest.fixture
def client(tmp_settings: Settings) -> Iterator[TestClient]:
    yield from _client(tmp_settings)


def _seed(client: TestClient, settings: Settings) -> tuple[Path, str]:
    root = settings.database_path.parent / "demo"
    write_clean_project(root)
    register_and_index(client, project_id="demo", root=root, languages=["python"])
    ingested = client.post("/v1/memory/ingest", json=memory_payload())
    assert ingested.status_code == 201, ingested.text
    return root, str(ingested.json()["memory_id"])


def test_default_allowed_hosts_and_env_parsing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    defaults = Settings(database_path=tmp_path / "defaults.db")
    assert defaults.allowed_hosts == ["127.0.0.1", "localhost", "[::1]"]

    monkeypatch.setenv("MNEMORA_ALLOWED_HOSTS", "127.0.0.1, localhost, api.local")
    configured = Settings(database_path=tmp_path / "configured.db")
    assert configured.allowed_hosts == ["127.0.0.1", "localhost", "api.local"]


@pytest.mark.parametrize(
    "host",
    ["127.0.0.1:8000", "localhost:8000", "[::1]:8000", "127.0.0.1", "LOCALHOST"],
)
def test_loopback_hosts_are_accepted(tmp_path: Path, host: str) -> None:
    settings = Settings(database_path=tmp_path / "loopback.db", sqlite_busy_timeout_ms=1000)
    app = create_app(settings)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        response = client.get("/v1/console/memories", headers={"Host": host})

    assert response.status_code == 200, response.text


def test_default_host_config_rejects_testserver(tmp_path: Path) -> None:
    settings = Settings(database_path=tmp_path / "no-testserver.db", sqlite_busy_timeout_ms=1000)
    app = create_app(settings)
    with TestClient(app) as client:
        response = client.get("/v1/console/memories")

    assert response.status_code == 400, response.text
    assert response.json() == {"detail": "invalid host header"}


def test_testserver_host_is_allowed_when_configured_by_fixture(tmp_settings: Settings) -> None:
    app = create_app(tmp_settings)
    with TestClient(app) as client:
        response = client.get("/v1/console/memories")

    assert response.status_code == 200, response.text


def test_foreign_host_rejects_listing_memories_registration_and_code_explore_without_mutation(
    client: TestClient, tmp_settings: Settings
) -> None:
    root, _memory_id = _seed(client, tmp_settings)
    memory_before = counts(tmp_settings)
    code_before = table_snapshot(tmp_settings, CODE_TABLES)
    foreign_host = {"Host": "evil.example:8000"}

    requests = [
        ("GET", "/v1/console/memories", {}),
        (
            "GET",
            "/v1/memory/search",
            {"params": {"q": "WAL", "project_id": "proj-1", "states": "CANDIDATE"}},
        ),
        (
            "PUT",
            "/v1/projects/demo/code",
            {"json": project_payload(root, languages=["python"])},
        ),
        (
            "POST",
            "/v1/projects/demo/code/explore",
            {"json": {"query": "announce"}},
        ),
        (
            "POST",
            "/v1/memory/ingest",
            {"json": memory_payload(idempotency_key="host-rejected")},
        ),
    ]
    for method, path, kwargs in requests:
        response = client.request(method, path, headers=foreign_host, **kwargs)
        assert response.status_code == 400, (method, path, response.text)
        assert response.json() == {"detail": "invalid host header"}

    assert counts(tmp_settings) == memory_before
    assert table_snapshot(tmp_settings, CODE_TABLES) == code_before


def test_host_validation_uses_configured_allowed_hosts(tmp_path: Path) -> None:
    settings = Settings(
        database_path=tmp_path / "custom-hosts.db",
        sqlite_busy_timeout_ms=1000,
        allowed_hosts=["127.0.0.1", "api.local"],
    )
    app = create_app(settings)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        accepted = client.get("/v1/console/memories", headers={"Host": "api.local:9000"})
        rejected = client.get("/v1/console/memories", headers={"Host": "localhost:8000"})

    assert accepted.status_code == 200, accepted.text
    assert rejected.status_code == 400, rejected.text
    assert rejected.json() == {"detail": "invalid host header"}


def test_missing_and_malformed_host_headers_are_rejected(tmp_path: Path) -> None:
    settings = Settings(database_path=tmp_path / "bad-hosts.db", sqlite_busy_timeout_ms=1000)
    app = create_app(settings)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        for host in ("", "localhost:not-a-port", "127.0.0.1:8000:9000", "user@localhost"):
            response = client.get("/v1/console/memories", headers={"Host": host})
            assert response.status_code == 400, (host, response.text)
            assert response.json() == {"detail": "invalid host header"}


def test_foreign_origin_is_rejected_on_mutations_without_changing_data(
    client: TestClient, tmp_settings: Settings
) -> None:
    root, _memory_id = _seed(client, tmp_settings)
    memory_before = counts(tmp_settings)
    code_before = table_snapshot(tmp_settings, CODE_TABLES)

    requests = [
        (
            "POST",
            "/v1/memory/ingest",
            {
                "json": memory_payload(
                    content="foreign origin content",
                    idempotency_key="origin-rejected",
                )
            },
        ),
        (
            "PUT",
            "/v1/projects/demo/code",
            {"json": project_payload(root, languages=["python"])},
        ),
        (
            "POST",
            "/v1/projects/demo/code/explore",
            {"json": {"query": "announce"}},
        ),
    ]
    for origin in ("https://evil.example", "http://evil.example:8000", "null"):
        for method, path, kwargs in requests:
            response = client.request(
                method,
                path,
                headers={"Origin": origin},
                **kwargs,
            )
            assert response.status_code == 403, (origin, method, path, response.text)
            assert response.json() == {"detail": "origin not allowed"}

    assert counts(tmp_settings) == memory_before
    assert table_snapshot(tmp_settings, CODE_TABLES) == code_before


def test_requests_without_origin_and_loopback_origins_are_allowed(
    client: TestClient, tmp_settings: Settings
) -> None:
    root, _memory_id = _seed(client, tmp_settings)

    no_origin = client.post(
        "/v1/projects/demo/code/explore",
        json={"query": "announce"},
    )
    assert no_origin.status_code == 200, no_origin.text

    for origin in ("http://127.0.0.1:8000", "http://localhost:3000", "http://[::1]:8000"):
        mutated = client.put(
            "/v1/projects/demo/code",
            json=project_payload(root, languages=["python"]),
            headers={"Origin": origin},
        )
        assert mutated.status_code == 200, (origin, mutated.text)

    ingested = client.post(
        "/v1/memory/ingest",
        json=memory_payload(
            content="loopback origin content",
            idempotency_key="loopback-origin",
        ),
        headers={"Origin": "http://127.0.0.1:8000"},
    )
    assert ingested.status_code == 201, ingested.text


def test_foreign_origin_on_read_requests_remains_allowed(
    client: TestClient, tmp_settings: Settings
) -> None:
    _seed(client, tmp_settings)

    response = client.get(
        "/v1/console/memories",
        headers={"Origin": "https://evil.example"},
    )

    assert response.status_code == 200, response.text
