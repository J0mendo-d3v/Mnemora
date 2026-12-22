"""HTTP security tests for the Phase 5 capture journal endpoints (S9; D3, D4)."""

from __future__ import annotations

import json
from typing import Any

import pytest
from fastapi.testclient import TestClient

from capture_api_support import (
    OTHER_PROJECT,
    OTHER_TENANT,
    PROJECT,
    SESSION,
    auth_value,
    capture_counts,
    event_payload,
    events_body,
)
from mnemora.api import create_app
from mnemora.config.settings import Settings
from mnemora.contracts.export import build_openapi_document
from mnemora.infra.sqlite.capture_events import SqliteCaptureEventRepository


def _openapi_capture_routes() -> tuple[tuple[str, str], ...]:
    document: dict[str, Any] = build_openapi_document()
    routes: list[tuple[str, str]] = []
    for path, methods in document["paths"].items():
        if not path.startswith("/v1/capture"):
            continue
        for method in methods:
            if method in {"get", "post", "put", "patch", "delete"}:
                routes.append((method.upper(), path))
    return tuple(sorted(routes))


CAPTURE_ROUTES = _openapi_capture_routes()


def _request_for(
    client: TestClient,
    method: str,
    template: str,
    *,
    headers: dict[str, str] | None = None,
    params: dict[str, str] | None = None,
) -> Any:
    if method == "POST" and template == "/v1/capture/events":
        return client.post(
            template,
            json=events_body(event_payload(seq=0)),
            headers=headers,
            params=params,
        )
    if method == "GET" and template == "/v1/capture/sessions":
        return client.get(
            template,
            params={"project_id": PROJECT, **(params or {})},
            headers=headers,
        )
    if method == "GET" and template == "/v1/capture/sessions/{session_id}/snapshot":
        return client.get(
            template.format(session_id=SESSION),
            params={"project_id": PROJECT, **(params or {})},
            headers=headers,
        )
    raise AssertionError(f"unhandled capture route: {method} {template}")


def test_openapi_capture_routes_cover_documented_templates() -> None:
    assert set(CAPTURE_ROUTES) == {
        ("GET", "/v1/capture/sessions"),
        ("GET", "/v1/capture/sessions/{session_id}/snapshot"),
        ("POST", "/v1/capture/events"),
    }


@pytest.mark.parametrize(("method", "template"), CAPTURE_ROUTES)
def test_capture_routes_require_bearer_when_configured(
    tmp_path, method: str, template: str
) -> None:
    value = auth_value()
    settings = Settings(
        database_path=tmp_path / "auth.db",
        sqlite_busy_timeout_ms=1000,
        api_token=value,
    )
    app = create_app(settings)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        seeded = client.post(
            "/v1/capture/events",
            json=events_body(event_payload(seq=0)),
            headers={"Authorization": f"Bearer {value}"},
        )
        assert seeded.status_code == 200, seeded.text

        for bad_headers in (
            None,
            {"Authorization": f"Bearer wrong-{method.lower()}-value"},
            {"Authorization": "Basic Zml4dHVyZQ=="},
        ):
            response = _request_for(client, method, template, headers=bad_headers)
            assert response.status_code == 401, (method, template, response.text)
            assert response.json() == {"detail": "authentication required"}
            assert response.headers["WWW-Authenticate"] == "Bearer"

        accepted = _request_for(
            client,
            method,
            template,
            headers={"Authorization": f"Bearer {value}"},
        )
        assert accepted.status_code == 200, (method, template, accepted.text)


def test_capture_routes_reject_foreign_tenant_without_mutation(tmp_path) -> None:
    settings = Settings(database_path=tmp_path / "tenant.db", sqlite_busy_timeout_ms=1000)
    app = create_app(settings)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        seeded = client.post("/v1/capture/events", json=events_body(event_payload(seq=0)))
        assert seeded.status_code == 200, seeded.text
        before = capture_counts(settings)

        foreign_requests = (
            client.post(
                "/v1/capture/events",
                json=events_body(event_payload(seq=1)),
                params={"tenant_id": OTHER_TENANT},
            ),
            client.get(
                "/v1/capture/sessions",
                params={"project_id": PROJECT, "tenant_id": OTHER_TENANT},
            ),
            client.get(
                f"/v1/capture/sessions/{SESSION}/snapshot",
                params={"project_id": PROJECT, "tenant_id": OTHER_TENANT},
            ),
        )
        for response in foreign_requests:
            assert response.status_code == 403, response.text
            assert response.json() == {"detail": "tenant not allowed"}

        event_tenant = client.post(
            "/v1/capture/events",
            json=events_body(
                event_payload(seq=1, tenant_id=OTHER_TENANT),
                project_id=PROJECT,
            ),
        )
        assert event_tenant.status_code == 403, event_tenant.text
        assert event_tenant.json() == {"detail": "tenant not allowed"}
        assert capture_counts(settings) == before

        cross_project = client.get(
            f"/v1/capture/sessions/{SESSION}/snapshot",
            params={"project_id": OTHER_PROJECT},
        )
        assert cross_project.status_code == 404, cross_project.text


def test_capture_unexpected_error_returns_generic_500_with_sanitized_log(
    tmp_path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    value = auth_value()
    settings = Settings(
        database_path=tmp_path / "errors.db",
        sqlite_busy_timeout_ms=1000,
        api_token=value,
    )
    app = create_app(settings)
    marker = "captured-event-marker-value"

    def fail_append(self: object, batch: object) -> object:
        del self, batch
        raise RuntimeError("backend exploded")

    monkeypatch.setattr(SqliteCaptureEventRepository, "append_batch", fail_append)
    with TestClient(app, base_url="http://127.0.0.1", raise_server_exceptions=False) as client:
        capsys.readouterr()
        response = client.post(
            "/v1/capture/events",
            json=events_body(event_payload(seq=0, evidence_ref=marker)),
            headers={"Authorization": f"Bearer {value}"},
        )

    assert response.status_code == 500, response.text
    assert response.json() == {"detail": "internal error"}
    assert marker not in response.text
    events = [json.loads(line) for line in capsys.readouterr().out.splitlines() if line.strip()]
    errors = [event for event in events if event.get("event") == "api_endpoint_internal_error"]
    assert len(errors) == 1
    payload = errors[0]
    logged = json.dumps(payload, ensure_ascii=False)
    assert marker not in logged
    assert value not in logged
    assert payload["route"] == "submit_capture_events"
    assert payload["method"] == "POST"
    assert "Traceback" in payload["exception"]
    assert "RuntimeError" in payload["exception"]


def test_capture_events_reject_event_project_mismatch_with_422(tmp_path) -> None:
    settings = Settings(
        database_path=tmp_path / "project-mismatch.db",
        sqlite_busy_timeout_ms=1000,
    )
    app = create_app(settings)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        response = client.post(
            "/v1/capture/events",
            json=events_body(event_payload(seq=0, project_id=OTHER_PROJECT)),
        )

    assert response.status_code == 422, response.text
    assert response.json() == {"detail": "events.0.project_id: must match project_id"}
    assert capture_counts(settings) == {
        "capture_sessions": 0,
        "capture_events": 0,
        "capture_watermarks": 0,
    }
