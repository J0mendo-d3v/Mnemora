"""HTTP tests for server-side tenant authority and optional bearer auth (R1-001)."""

from __future__ import annotations

import hmac
import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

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


@pytest.fixture
def client(tmp_settings: Settings) -> Iterator[TestClient]:
    app = create_app(tmp_settings)
    with TestClient(app, base_url="http://127.0.0.1") as test_client:
        yield test_client


def _log_events(capsys: pytest.CaptureFixture[str]) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []
    for line in capsys.readouterr().out.splitlines():
        if not line.strip():
            continue
        events.append(json.loads(line))
    return events


def _code_requests(root: Path) -> list[tuple[str, str, dict[str, Any]]]:
    prefix = "/v1/projects/demo/code"
    qualified = {"qualified_name": "pkg.services.announce"}
    return [
        ("PUT", prefix, {"json": project_payload(root, languages=["python"])}),
        ("POST", f"{prefix}/index", {}),
        ("POST", f"{prefix}/sync", {}),
        ("GET", f"{prefix}/status", {}),
        ("GET", f"{prefix}/search", {"params": {"q": "announce"}}),
        ("GET", f"{prefix}/symbol", {"params": dict(qualified)}),
        ("GET", f"{prefix}/callers", {"params": dict(qualified)}),
        ("GET", f"{prefix}/callees", {"params": dict(qualified)}),
        ("GET", f"{prefix}/dependencies", {"params": dict(qualified)}),
        ("GET", f"{prefix}/inheritance", {"params": dict(qualified)}),
        ("GET", f"{prefix}/implementations", {"params": dict(qualified)}),
        ("GET", f"{prefix}/neighborhood", {"params": dict(qualified)}),
        ("GET", f"{prefix}/impact", {"params": dict(qualified)}),
        ("POST", f"{prefix}/explore", {"json": {"query": "announce"}}),
    ]


def test_settings_tenant_and_token_defaults_and_environment(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    defaults = Settings(database_path=tmp_path / "defaults.db")
    assert defaults.tenant_id == "default"
    assert defaults.api_token is None

    monkeypatch.setenv("MNEMORA_TENANT_ID", "acme")
    monkeypatch.setenv("MNEMORA_API_TOKEN", "fixture-api-token")
    configured = Settings(database_path=tmp_path / "configured.db")
    assert configured.tenant_id == "acme"
    assert configured.api_token == "fixture-api-token"


def test_api_token_absent_is_none_and_valid_token_kept_verbatim(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.delenv("MNEMORA_API_TOKEN", raising=False)
    assert Settings(database_path=tmp_path / "absent.db").api_token is None

    token = "fixture-secret-token"
    monkeypatch.setenv("MNEMORA_API_TOKEN", token)
    configured = Settings(database_path=tmp_path / "valid.db")
    assert configured.api_token == token


@pytest.mark.parametrize("value", ["", "   ", "\t\n "])
def test_api_token_present_but_blank_fails_closed(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, value: str
) -> None:
    message = (
        "MNEMORA_API_TOKEN is set but empty; unset it to run without authentication "
        "or provide a token of at least 16 characters"
    )
    monkeypatch.setenv("MNEMORA_API_TOKEN", value)
    with pytest.raises(ValidationError) as env_error:
        Settings(database_path=tmp_path / "blank-env.db")
    assert message in str(env_error.value)

    with pytest.raises(ValidationError) as setting_error:
        Settings(database_path=tmp_path / "blank-setting.db", api_token=value)
    assert message in str(setting_error.value)


def test_api_token_too_short_is_rejected(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("MNEMORA_API_TOKEN", "fifteen-chars!!")
    with pytest.raises(ValidationError) as error:
        Settings(database_path=tmp_path / "short.db")
    assert "MNEMORA_API_TOKEN must be at least 16 characters" in str(error.value)


@pytest.mark.parametrize(
    "value",
    [
        "  fixture-api-token  ",
        "fixture api token-1234",
        "fixture-api-token\x00",
        "fixture-api-token\t1234",
        "fixture-api-token\n1234",
        "fixture-api-token\x7f1234",
        " " * 16 + "x",
    ],
)
def test_api_token_with_whitespace_or_control_characters_is_rejected(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, value: str
) -> None:
    message = "MNEMORA_API_TOKEN must not contain whitespace or control characters"
    if "\x00" not in value:
        monkeypatch.setenv("MNEMORA_API_TOKEN", value)
        with pytest.raises(ValidationError) as env_error:
            Settings(database_path=tmp_path / "whitespace-env.db")
        assert message in str(env_error.value)

    with pytest.raises(ValidationError) as setting_error:
        Settings(database_path=tmp_path / "whitespace-setting.db", api_token=value)
    assert message in str(setting_error.value)


def test_startup_warns_once_when_api_token_unset(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("MNEMORA_API_TOKEN", raising=False)
    create_app(Settings(database_path=tmp_path / "warn.db"))
    events = _log_events(capsys)
    warnings = [event for event in events if event.get("event") == "api.unauthenticated"]
    assert len(warnings) == 1
    assert warnings[0]["level"] == "warning"
    assert "MNEMORA_API_TOKEN is not set" in warnings[0]["detail"]


def test_startup_does_not_warn_when_api_token_set(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    create_app(Settings(database_path=tmp_path / "token.db", api_token="fixture-token-1234"))
    events = _log_events(capsys)
    assert not [event for event in events if event.get("event") == "api.unauthenticated"]


def test_code_endpoints_reject_foreign_tenant_without_mutation(
    client: TestClient, tmp_settings: Settings
) -> None:
    root = tmp_settings.database_path.parent / "demo"
    write_clean_project(root)
    register_and_index(client, project_id="demo", root=root, languages=["python"])
    before = table_snapshot(tmp_settings, CODE_TABLES)

    for method, path, kwargs in _code_requests(root):
        request_kwargs = dict(kwargs)
        request_kwargs["params"] = {**kwargs.get("params", {}), "tenant_id": "other"}
        response = client.request(method, path, **request_kwargs)
        assert response.status_code == 403, (method, path, response.text)
        assert response.json() == {"detail": "tenant not allowed"}

    assert table_snapshot(tmp_settings, CODE_TABLES) == before


def test_memory_endpoints_reject_foreign_tenant_without_mutation(
    client: TestClient, tmp_settings: Settings
) -> None:
    created = client.post("/v1/memory/ingest", json=memory_payload())
    assert created.status_code == 201
    memory_id = str(created.json()["memory_id"])
    before = counts(tmp_settings)

    ingest = client.post(
        "/v1/memory/ingest",
        json=memory_payload(
            content="foreign tenant content",
            idempotency_key="foreign-key",
            tenant_id="other",
        ),
    )
    search = client.get(
        "/v1/memory/search",
        params={"q": "WAL", "project_id": "proj-1", "tenant_id": "other"},
    )
    lookup = client.get(
        f"/v1/memory/{memory_id}",
        params={"project_id": "proj-1", "tenant_id": "other"},
    )
    for response in (ingest, search, lookup):
        assert response.status_code == 403, response.text
        assert response.json() == {"detail": "tenant not allowed"}
    assert counts(tmp_settings) == before


def test_memory_omitted_and_matching_tenant_work(client: TestClient) -> None:
    created = client.post("/v1/memory/ingest", json=memory_payload())
    assert created.status_code == 201
    memory_id = str(created.json()["memory_id"])

    for params in (
        {"q": "WAL", "project_id": "proj-1", "states": "CANDIDATE"},
        {"q": "WAL", "project_id": "proj-1", "states": "CANDIDATE", "tenant_id": "default"},
    ):
        search = client.get("/v1/memory/search", params=params)
        assert search.status_code == 200, search.text
        assert [item["memory_id"] for item in search.json()["results"]] == [memory_id]

    for params in (
        {"project_id": "proj-1"},
        {"project_id": "proj-1", "tenant_id": "default"},
    ):
        lookup = client.get(f"/v1/memory/{memory_id}", params=params)
        assert lookup.status_code == 200, lookup.text
        assert lookup.json()["tenant_id"] == "default"


def test_server_tenant_is_authoritative_when_configured(tmp_path: Path) -> None:
    settings = Settings(
        database_path=tmp_path / "tenant.db",
        sqlite_busy_timeout_ms=1000,
        tenant_id="acme",
    )
    app = create_app(settings)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        root = tmp_path / "demo"
        write_clean_project(root)
        registered = client.put(
            "/v1/projects/demo/code",
            json=project_payload(root, languages=["python"]),
        )
        assert registered.status_code == 200, registered.text
        assert registered.json()["tenant_id"] == "acme"
        indexed = client.post("/v1/projects/demo/code/index")
        assert indexed.status_code == 200, indexed.text
        assert indexed.json()["tenant_id"] == "acme"

        omitted = client.get("/v1/projects/demo/code/status")
        assert omitted.status_code == 200, omitted.text
        assert omitted.json()["tenant_id"] == "acme"
        matching = client.get("/v1/projects/demo/code/status", params={"tenant_id": "acme"})
        assert matching.status_code == 200, matching.text
        foreign = client.get("/v1/projects/demo/code/status", params={"tenant_id": "default"})
        assert foreign.status_code == 403
        assert foreign.json() == {"detail": "tenant not allowed"}

        body = memory_payload(idempotency_key="acme-memory")
        body.pop("tenant_id")
        ingested = client.post("/v1/memory/ingest", json=body)
        assert ingested.status_code == 201, ingested.text
        memory_id = str(ingested.json()["memory_id"])
        looked_up = client.get(f"/v1/memory/{memory_id}", params={"project_id": "proj-1"})
        assert looked_up.status_code == 200, looked_up.text
        assert looked_up.json()["tenant_id"] == "acme"
        explicit = client.get(
            f"/v1/memory/{memory_id}",
            params={"project_id": "proj-1", "tenant_id": "acme"},
        )
        assert explicit.status_code == 200, explicit.text
        foreign_lookup = client.get(
            f"/v1/memory/{memory_id}",
            params={"project_id": "proj-1", "tenant_id": "default"},
        )
        assert foreign_lookup.status_code == 403
        assert foreign_lookup.json() == {"detail": "tenant not allowed"}


def test_bearer_token_required_on_every_v1_route_and_health_stays_open(tmp_path: Path) -> None:
    settings = Settings(
        database_path=tmp_path / "auth.db",
        sqlite_busy_timeout_ms=1000,
        api_token="fixture-secret-token",
    )
    app = create_app(settings)
    headers = {"Authorization": "Bearer fixture-secret-token"}
    with TestClient(app, base_url="http://127.0.0.1") as client:
        assert client.get("/health").status_code == 200
        assert client.get("/diagnostics").status_code == 200

        root = tmp_path / "demo"
        write_clean_project(root)
        registered = client.put(
            "/v1/projects/demo/code",
            json=project_payload(root, languages=["python"]),
            headers=headers,
        )
        assert registered.status_code == 200, registered.text
        indexed = client.post("/v1/projects/demo/code/index", headers=headers)
        assert indexed.status_code == 200, indexed.text
        ingest_body = memory_payload(idempotency_key="auth-memory")
        ingested = client.post("/v1/memory/ingest", json=ingest_body, headers=headers)
        assert ingested.status_code == 201, ingested.text
        memory_id = str(ingested.json()["memory_id"])

        requests = [
            *_code_requests(root),
            ("POST", "/v1/memory/ingest", {"json": ingest_body}),
            (
                "GET",
                "/v1/memory/search",
                {"params": {"q": "WAL", "project_id": "proj-1", "states": "CANDIDATE"}},
            ),
            ("GET", f"/v1/memory/{memory_id}", {"params": {"project_id": "proj-1"}}),
        ]
        for method, path, kwargs in requests:
            for bad_headers in (
                None,
                {"Authorization": "Bearer wrong-token"},
                {"Authorization": "Basic Zml4dHVyZQ=="},
            ):
                response = client.request(method, path, headers=bad_headers, **kwargs)
                assert response.status_code == 401, (method, path, response.text)
                assert response.json() == {"detail": "authentication required"}
                assert response.headers["WWW-Authenticate"] == "Bearer"

        for method, path, kwargs in requests:
            response = client.request(method, path, headers=headers, **kwargs)
            assert response.status_code < 400, (method, path, response.text)


def test_bearer_token_http_exact_match_and_header_whitespace(tmp_path: Path) -> None:
    token = "fixture-secret-token"
    settings = Settings(
        database_path=tmp_path / "http-token.db",
        sqlite_busy_timeout_ms=1000,
        api_token=token,
    )
    app = create_app(settings)
    url = "/v1/projects/demo/code/status"
    with TestClient(app, base_url="http://127.0.0.1") as client:
        accepted = client.get(url, headers={"Authorization": f"Bearer {token}"})
        assert accepted.status_code == 404, accepted.text

        for variant in (token.upper(), token[:-1] + ("X" if token[-1] != "X" else "Y")):
            rejected = client.get(url, headers={"Authorization": f"Bearer {variant}"})
            assert rejected.status_code == 401, rejected.text
            assert rejected.json() == {"detail": "authentication required"}
            assert rejected.headers["WWW-Authenticate"] == "Bearer"

        padded = client.get(url, headers={"Authorization": f"Bearer   {token}   "})
        assert padded.status_code == 404, padded.text


def test_bearer_token_uses_constant_time_comparison(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = Settings(
        database_path=tmp_path / "constant-time.db",
        sqlite_busy_timeout_ms=1000,
        api_token="fixture-secret-token",
    )
    calls: list[tuple[str, str]] = []
    real_compare = hmac.compare_digest

    def spy(left: str, right: str) -> bool:
        calls.append((left, right))
        return real_compare(left, right)

    monkeypatch.setattr("mnemora.api.auth.hmac.compare_digest", spy)
    app = create_app(settings)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        invalid = client.get(
            "/v1/projects/demo/code/status",
            headers={"Authorization": "Bearer wrong-token"},
        )
        assert invalid.status_code == 401
        valid = client.get(
            "/v1/projects/demo/code/status",
            headers={"Authorization": "Bearer fixture-secret-token"},
        )
        assert valid.status_code == 404
    assert calls


def test_api_sends_no_permissive_cors_headers(client: TestClient) -> None:
    response = client.get("/health", headers={"Origin": "https://evil.example"})
    assert response.status_code == 200
    assert "access-control-allow-origin" not in response.headers

    preflight = client.options(
        "/v1/memory/ingest",
        headers={
            "Origin": "https://evil.example",
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "authorization,content-type",
        },
    )
    assert "access-control-allow-origin" not in preflight.headers
