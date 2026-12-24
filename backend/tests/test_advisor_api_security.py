"""HTTP security, isolation and error-boundary tests for Phase 4 routes."""

from __future__ import annotations

import json
import sqlite3
import tempfile
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from urllib.parse import quote

import pytest
from fastapi.testclient import TestClient

from advisor_api_support import (
    audit_rows,
    context_payload,
    evaluate_payload,
    row_count,
    seed_filter_corpus,
    table_snapshot,
)
from context_engine_support import add_memory, open_database
from mnemora.api import create_app
from mnemora.config.settings import Settings
from mnemora.infra.sqlite.error_translation import translate_storage_errors

HTTP_METHODS = {"get", "post", "put", "patch", "delete"}
EXPECTED_ROUTES = {
    ("POST", "/v1/advisor/evaluate"),
    ("GET", "/v1/advisor/verdicts/{verdict_id}"),
    ("GET", "/v1/advisor/verdicts"),
    ("POST", "/v1/advisor/verdicts/{verdict_id}/decision"),
    ("GET", "/v1/projects/{project_id}/profile"),
    ("PUT", "/v1/projects/{project_id}/profile"),
    ("POST", "/v1/context/build"),
}


def _is_new_route(path: str) -> bool:
    return (
        path.startswith("/v1/advisor")
        or path.startswith("/v1/context")
        or path.endswith("/profile")
    )


def _discover_routes() -> list[tuple[str, str]]:
    with tempfile.TemporaryDirectory(prefix="mnemora-routes-") as scratch:
        settings = Settings(
            database_path=Path(scratch) / "routes.db",
            sqlite_busy_timeout_ms=1000,
        )
        document: dict[str, Any] = create_app(settings).openapi()
    routes: list[tuple[str, str]] = []
    for path, methods in document["paths"].items():
        if not _is_new_route(path):
            continue
        for method in methods:
            if method in HTTP_METHODS:
                routes.append((method.upper(), path))
    return sorted(routes)


ROUTES = _discover_routes()


def _resolve_path(path: str) -> str:
    return path.replace("{verdict_id}", "missing-verdict").replace("{project_id}", "proj-1")


def _request_kwargs(method: str, path: str) -> dict[str, Any]:
    if path == "/v1/advisor/evaluate" and method == "POST":
        return {"json": evaluate_payload()}
    if path == "/v1/advisor/verdicts/{verdict_id}/decision" and method == "POST":
        return {"params": {"project_id": "proj-1"}, "json": {"outcome": "ACCEPT"}}
    if path in {
        "/v1/advisor/verdicts",
        "/v1/advisor/verdicts/{verdict_id}",
    }:
        return {"params": {"project_id": "proj-1"}}
    if path.endswith("/profile") and method == "PUT":
        return {"json": {}}
    if path == "/v1/context/build" and method == "POST":
        return {"json": context_payload()}
    return {}


@pytest.fixture
def client(tmp_settings: Settings) -> Iterator[TestClient]:
    app = create_app(tmp_settings)
    with TestClient(app, base_url="http://127.0.0.1") as test_client:
        yield test_client


def test_discovered_new_routes_include_every_phase4_endpoint() -> None:
    assert set(ROUTES) == EXPECTED_ROUTES


@pytest.mark.parametrize(("method", "path"), ROUTES)
def test_foreign_tenant_is_rejected_on_every_new_route(
    client: TestClient, tmp_settings: Settings, method: str, path: str
) -> None:
    before = table_snapshot(tmp_settings, ("advisor_", "audit_"))
    kwargs = _request_kwargs(method, path)
    params = dict(kwargs.get("params", {}))
    params["tenant_id"] = "other-tenant"
    request_kwargs = {**kwargs, "params": params}

    response = client.request(method, _resolve_path(path), **request_kwargs)

    assert response.status_code == 403, (method, path, response.text)
    assert response.json() == {"detail": "tenant not allowed"}
    assert table_snapshot(tmp_settings, ("advisor_", "audit_")) == before


@pytest.mark.parametrize(("method", "path"), ROUTES)
def test_token_required_on_every_new_route(tmp_path: Path, method: str, path: str) -> None:
    settings = Settings(
        database_path=tmp_path / "token.db",
        sqlite_busy_timeout_ms=1000,
        api_token="fixture-secret-token",
    )
    app = create_app(settings)
    kwargs = _request_kwargs(method, path)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        for headers in (
            None,
            {"Authorization": "Bearer wrong-token"},
            {"Authorization": "Basic Zml4dHVyZQ=="},
        ):
            response = client.request(method, _resolve_path(path), headers=headers, **kwargs)
            assert response.status_code == 401, (method, path, response.text)
            assert response.json() == {"detail": "authentication required"}
            assert response.headers["WWW-Authenticate"] == "Bearer"


def test_evaluate_decision_and_context_build_leave_readonly_tables_identical(
    client: TestClient, tmp_settings: Settings
) -> None:
    seed_filter_corpus(tmp_settings)
    before = table_snapshot(tmp_settings)

    evaluated = client.post("/v1/advisor/evaluate", json=evaluate_payload(question="wal mode"))
    assert evaluated.status_code == 200, evaluated.text
    verdict_id = evaluated.json()["verdict_id"]
    decided = client.post(
        f"/v1/advisor/verdicts/{verdict_id}/decision",
        params={"project_id": "proj-1"},
        json={"outcome": "ACCEPT", "reason": "wal mode evidence is sufficient"},
    )
    assert decided.status_code == 200, decided.text
    built = client.post("/v1/context/build", json=context_payload())
    assert built.status_code == 200, built.text

    assert table_snapshot(tmp_settings) == before
    assert row_count(tmp_settings, "advisor_verdicts") == 1
    assert row_count(tmp_settings, "advisor_decisions") == 1
    assert row_count(tmp_settings, "audit_events") == 2


def test_audit_events_never_store_question_memory_or_reason_text(
    client: TestClient, tmp_settings: Settings
) -> None:
    conn = open_database(tmp_settings.database_path)
    try:
        add_memory(
            conn,
            "wal mode QUESTION_MARKER_BETA_417 MEMORY_MARKER_ALPHA_918",
            reference="ref-marker-audit",
            key="marker-audit",
        )
    finally:
        conn.close()

    evaluated = client.post(
        "/v1/advisor/evaluate",
        json=evaluate_payload(question="wal mode QUESTION_MARKER_BETA_417"),
    )
    assert evaluated.status_code == 200, evaluated.text
    verdict_id = evaluated.json()["verdict_id"]
    decided = client.post(
        f"/v1/advisor/verdicts/{verdict_id}/decision",
        params={"project_id": "proj-1"},
        json={"outcome": "ACCEPT", "reason": "REASON_MARKER_GAMMA_683"},
    )
    assert decided.status_code == 200, decided.text
    updated = client.put("/v1/projects/proj-1/profile", json={"context_budget_bytes": 4096})
    assert updated.status_code == 200, updated.text

    rows = audit_rows(tmp_settings)
    assert [row["action"] for row in rows] == [
        "advisor.evaluate",
        "advisor.decision",
        "advisor.profile_updated",
    ]
    rendered = " ".join(row["payload"] for row in rows)
    for marker in (
        "QUESTION_MARKER_BETA_417",
        "MEMORY_MARKER_ALPHA_918",
        "REASON_MARKER_GAMMA_683",
    ):
        assert marker not in rendered


def _raise_busy(*args: object, **kwargs: object) -> None:
    del args, kwargs
    raise sqlite3.OperationalError("database is locked")


def _raise_busy_lexical(self: object, request: object, *, limit: int) -> None:
    del self, request, limit
    with translate_storage_errors():
        raise sqlite3.OperationalError("database is locked")


BUSY_CASES = [
    (
        "mnemora.infra.sqlite.advisor_profiles.SqliteAdvisorProfileRepository.get",
        "POST",
        "/v1/advisor/evaluate",
        "evaluate",
    ),
    (
        "mnemora.infra.sqlite.advisor_verdicts.SqliteAdvisorVerdictRepository.get",
        "GET",
        "/v1/advisor/verdicts/missing-verdict",
        "verdict",
    ),
    (
        "mnemora.infra.sqlite.advisor_verdicts.SqliteAdvisorVerdictRepository.list_for_project",
        "GET",
        "/v1/advisor/verdicts",
        "verdict_list",
    ),
    (
        "mnemora.infra.sqlite.advisor_decisions.SqliteAdvisorDecisionRepository.append",
        "POST",
        "/v1/advisor/verdicts/missing-verdict/decision",
        "decision",
    ),
    (
        "mnemora.infra.sqlite.advisor_profiles.SqliteAdvisorProfileRepository.get",
        "GET",
        "/v1/projects/proj-1/profile",
        "profile_get",
    ),
    (
        "mnemora.infra.sqlite.advisor_profiles.SqliteAdvisorProfileRepository.upsert",
        "PUT",
        "/v1/projects/proj-1/profile",
        "profile_put",
    ),
    (
        "mnemora.infra.sqlite.context_channels.SqliteLexicalMemoryChannel.search",
        "POST",
        "/v1/context/build",
        "context_build",
    ),
]


def _busy_kwargs(kind: str) -> dict[str, Any]:
    if kind == "evaluate":
        return {"json": evaluate_payload()}
    if kind == "decision":
        return {"params": {"project_id": "proj-1"}, "json": {"outcome": "ACCEPT"}}
    if kind == "verdict_list":
        return {"params": {"project_id": "proj-1"}}
    if kind == "verdict":
        return {"params": {"project_id": "proj-1"}}
    if kind == "profile_put":
        return {"json": {}}
    if kind == "context_build":
        return {"json": context_payload()}
    return {}


@pytest.mark.parametrize(("target", "method", "path", "kind"), BUSY_CASES)
def test_sqlite_busy_maps_to_503_with_retry_after_on_new_routes(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    target: str,
    method: str,
    path: str,
    kind: str,
) -> None:
    settings = Settings(database_path=tmp_path / "busy.db", sqlite_busy_timeout_ms=1000)
    app = create_app(settings)
    if kind == "context_build":
        monkeypatch.setattr(target, _raise_busy_lexical)
    else:
        monkeypatch.setattr(target, _raise_busy)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        response = client.request(method, path, **_busy_kwargs(kind))

    assert response.status_code == 503, response.text
    assert response.json() == {"detail": "memory storage is busy; retry later"}
    assert response.headers["Retry-After"] == "1"


def test_unexpected_exception_returns_generic_500_with_sanitized_log(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    token = "fixture-secret-token"
    settings = Settings(
        database_path=tmp_path / "internal.db",
        sqlite_busy_timeout_ms=1000,
        api_token=token,
    )
    app = create_app(settings)
    marker = "LOG_MARKER_DO_NOT_LEAK_IN_BODY"

    def failing_update(self: object, profile: object) -> object:
        del self, profile
        raise RuntimeError(marker)

    monkeypatch.setattr("mnemora.api.dependencies.AdvisorServices.update_profile", failing_update)
    raw_project_id = "proj\x01\n\r\x1f" + "x" * 300
    encoded = quote(raw_project_id, safe="")
    with TestClient(app, base_url="http://127.0.0.1") as client:
        capsys.readouterr()
        response = client.put(
            f"/v1/projects/{encoded}/profile",
            json={},
            headers={"Authorization": f"Bearer {token}"},
        )

    assert response.status_code == 500
    assert response.json() == {"detail": "internal error"}
    assert marker not in response.text
    events = []
    for line in capsys.readouterr().out.splitlines():
        if line.strip():
            events.append(json.loads(line))
    errors = [event for event in events if event.get("event") == "api_endpoint_internal_error"]
    assert len(errors) == 1
    payload = errors[0]
    assert payload["method"] == "PUT"
    assert payload["tenant_id"] == "default"
    assert "Traceback" in payload["exception"]
    assert "RuntimeError" in payload["exception"]
    logged = json.dumps(payload, ensure_ascii=False)
    assert token not in logged
    logged_project_id = payload["project_id"]
    assert isinstance(logged_project_id, str)
    assert len(logged_project_id) <= 128
    assert logged_project_id.startswith("proj")
    for control in ("\x01", "\n", "\r", "\x1f"):
        assert control not in logged_project_id
