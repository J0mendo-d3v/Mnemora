"""HTTP error tests: pass-through HTTP errors, safe 422/503 and traceback logs."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any
from urllib.parse import quote

import pytest
from fastapi import APIRouter
from fastapi.testclient import TestClient
from starlette.exceptions import HTTPException as StarletteHTTPException

from code_api_support import (
    project_payload,
    register_and_index,
    scalar,
    write_clean_project,
)
from mnemora.api import create_app
from mnemora.api.dependencies import CodeServices
from mnemora.api.routers.code import _CodeAPIRoute
from mnemora.code_intel.discovery import FileDiscovery, ProjectTooLargeError
from mnemora.code_intel.freshness import FreshnessService
from mnemora.code_intel.registration import ProjectRegistration
from mnemora.config.settings import Settings
from mnemora.infra.sqlite import code_uow
from mnemora.infra.sqlite.code_projects import SqliteCodeProjectRepository
from mnemora.retrieval.service import RetrievalService


def _log_events(capsys: pytest.CaptureFixture[str]) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []
    for line in capsys.readouterr().out.splitlines():
        if not line.strip():
            continue
        events.append(json.loads(line))
    return events


def test_code_route_passes_plain_starlette_http_exception_through(tmp_path: Path) -> None:
    settings = Settings(database_path=tmp_path / "errors.db", sqlite_busy_timeout_ms=1000)
    app = create_app(settings)
    router = APIRouter(route_class=_CodeAPIRoute)

    @router.get("/_test/code-route-404")
    def raise_not_found() -> dict[str, str]:
        raise StarletteHTTPException(status_code=404, detail="not here")

    app.include_router(router)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        response = client.get("/_test/code-route-404")
    assert response.status_code == 404
    assert response.json() == {"detail": "not here"}


def test_code_unexpected_exception_logs_traceback_and_keeps_generic_body(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    settings = Settings(database_path=tmp_path / "code-log.db", sqlite_busy_timeout_ms=1000)
    app = create_app(settings)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        root = tmp_path / "generic"
        write_clean_project(root)
        registered = client.put(
            "/v1/projects/generic/code",
            json=project_payload(root, languages=["python"]),
        )
        assert registered.status_code == 200, registered.text
        capsys.readouterr()
        marker = "LOG_MARKER_DO_NOT_LEAK_IN_BODY"

        def failing_check(self: FreshnessService, project: object, **kwargs: object) -> object:
            del self, project, kwargs
            raise RuntimeError(marker)

        monkeypatch.setattr(FreshnessService, "check", failing_check)
        response = client.get("/v1/projects/generic/code/status")

    assert response.status_code == 500
    assert response.json() == {"detail": "internal error"}
    assert marker not in response.text
    events = _log_events(capsys)
    errors = [event for event in events if event.get("event") == "code_endpoint_internal_error"]
    assert len(errors) == 1
    payload = errors[0]
    assert payload["route"] == "get_code_status"
    assert payload["method"] == "GET"
    assert payload["project_id"] == "generic"
    assert payload["tenant_id"] == "default"
    assert "Traceback" in payload["exception"]
    assert "RuntimeError" in payload["exception"]


def test_code_unexpected_exception_sanitizes_project_id_and_hides_auth_header(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    settings = Settings(
        database_path=tmp_path / "sanitized-log.db",
        sqlite_busy_timeout_ms=1000,
        api_token="fixture-secret-token",
    )
    app = create_app(settings)

    def failing_load(self: CodeServices, tenant_id: str, project_id: str) -> object:
        del self, tenant_id, project_id
        raise RuntimeError("boom")

    monkeypatch.setattr(CodeServices, "load_project", failing_load)
    raw_project_id = "proj\x01\n\r\x1f" + "x" * 300
    encoded = quote(raw_project_id, safe="")
    with TestClient(app, base_url="http://127.0.0.1") as client:
        capsys.readouterr()
        response = client.get(
            f"/v1/projects/{encoded}/code/status",
            headers={"Authorization": "Bearer fixture-secret-token"},
        )

    assert response.status_code == 500
    assert response.json() == {"detail": "internal error"}
    events = _log_events(capsys)
    errors = [event for event in events if event.get("event") == "code_endpoint_internal_error"]
    assert len(errors) == 1
    payload = errors[0]
    logged = json.dumps(payload, ensure_ascii=False)
    assert "fixture-secret-token" not in logged
    assert "Traceback" in payload["exception"]
    logged_project_id = payload["project_id"]
    assert isinstance(logged_project_id, str)
    assert len(logged_project_id) <= 128
    assert logged_project_id.startswith("proj")
    assert not any(ord(char) < 0x20 or 0x7F <= ord(char) <= 0x9F for char in logged_project_id)
    for raw_control in ("\x01", "\n", "\r", "\x1f"):
        assert raw_control not in logged_project_id


@pytest.mark.parametrize("route_kind", ["memory", "code"])
def test_unexpected_exception_sanitizes_tenant_id_in_log_context(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    route_kind: str,
) -> None:
    raw_tenant_id = "tenant\x01\n\r\x1f" + "t" * 500
    settings = Settings(
        database_path=tmp_path / f"{route_kind}-tenant-log.db",
        sqlite_busy_timeout_ms=1000,
        tenant_id=raw_tenant_id,
    )
    app = create_app(settings)

    if route_kind == "memory":

        def failing_get_by_id(
            self: RetrievalService,
            memory_id: str,
            *,
            tenant_id: str | None = None,
            project_id: str | None = None,
        ) -> object:
            del self, memory_id, tenant_id, project_id
            raise RuntimeError("boom")

        monkeypatch.setattr(RetrievalService, "get_by_id", failing_get_by_id)
        method = "GET"
        path = "/v1/memory/memory-1"
        params: dict[str, str] = {"project_id": "proj-1"}
        event_name = "unhandled_request_error"
    else:

        def failing_load(self: CodeServices, tenant_id: str, project_id: str) -> object:
            del self, tenant_id, project_id
            raise RuntimeError("boom")

        monkeypatch.setattr(CodeServices, "load_project", failing_load)
        method = "GET"
        path = "/v1/projects/generic/code/status"
        params = {}
        event_name = "code_endpoint_internal_error"

    with TestClient(app, base_url="http://127.0.0.1", raise_server_exceptions=False) as client:
        capsys.readouterr()
        response = client.request(method, path, params=params)

    assert response.status_code == 500
    assert response.json() == {"detail": "internal error"}
    events = _log_events(capsys)
    errors = [event for event in events if event.get("event") == event_name]
    assert len(errors) == 1
    logged_tenant_id = errors[0]["tenant_id"]
    assert isinstance(logged_tenant_id, str)
    assert len(logged_tenant_id) <= 128
    assert logged_tenant_id.startswith("tenant")
    assert not any(ord(char) < 0x20 or 0x7F <= ord(char) <= 0x9F for char in logged_tenant_id)
    for raw_control in ("\x01", "\n", "\r", "\x1f"):
        assert raw_control not in logged_tenant_id


def test_global_unexpected_exception_logs_traceback_and_keeps_generic_body(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    settings = Settings(database_path=tmp_path / "global-log.db", sqlite_busy_timeout_ms=1000)
    app = create_app(settings)
    with TestClient(app, base_url="http://127.0.0.1", raise_server_exceptions=False) as client:
        capsys.readouterr()
        marker = "GLOBAL_LOG_MARKER"

        def failing_search(self: RetrievalService, query: object) -> object:
            del self, query
            raise RuntimeError(marker)

        monkeypatch.setattr(RetrievalService, "search", failing_search)
        response = client.get(
            "/v1/memory/search",
            params={"q": "marker", "project_id": "proj-1"},
        )

    assert response.status_code == 500
    assert response.json() == {"detail": "internal error"}
    assert marker not in response.text
    events = _log_events(capsys)
    errors = [event for event in events if event.get("event") == "unhandled_request_error"]
    assert len(errors) == 1
    payload = errors[0]
    assert payload["route"] == "search_memories"
    assert payload["method"] == "GET"
    assert payload["project_id"] == "proj-1"
    assert payload["tenant_id"] == "default"
    assert "Traceback" in payload["exception"]
    assert "RuntimeError" in payload["exception"]


def test_registration_too_large_returns_documented_422(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = Settings(database_path=tmp_path / "large.db", sqlite_busy_timeout_ms=1000)
    app = create_app(settings)

    def too_large(self: ProjectRegistration, **kwargs: object) -> object:
        del self, kwargs
        raise ProjectTooLargeError("project root is too large: walk entry limit exceeded")

    monkeypatch.setattr(ProjectRegistration, "register", too_large)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        root = tmp_path / "repo"
        root.mkdir()
        response = client.put(
            "/v1/projects/large/code",
            json=project_payload(root, languages=["python"]),
        )
    assert response.status_code == 422
    assert response.json() == {"detail": "project root is too large: walk entry limit exceeded"}
    assert scalar(settings, "SELECT COUNT(*) FROM code_projects") == 0


def test_registration_oserror_returns_422_without_server_paths(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = Settings(database_path=tmp_path / "oserror.db", sqlite_busy_timeout_ms=1000)
    app = create_app(settings)
    absolute_marker = "/absolute/server/secret/project-root"

    def failing_register(self: ProjectRegistration, **kwargs: object) -> object:
        del self, kwargs
        raise OSError(f"cannot read {absolute_marker}")

    monkeypatch.setattr(ProjectRegistration, "register", failing_register)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        root = tmp_path / "repo"
        root.mkdir()
        response = client.put(
            "/v1/projects/broken/code",
            json=project_payload(root, languages=["python"]),
        )
    assert response.status_code == 422
    assert response.json() == {"detail": "authorized project root cannot be read"}
    assert absolute_marker not in response.text
    assert "Traceback" not in response.text
    assert scalar(settings, "SELECT COUNT(*) FROM code_projects") == 0


def test_put_freshness_oserror_does_not_echo_server_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = Settings(
        database_path=tmp_path / "freshness-oserror.db", sqlite_busy_timeout_ms=1000
    )
    app = create_app(settings)
    absolute_marker = "/absolute/server/root/path"

    def failing_discover(self: FileDiscovery, project: object) -> object:
        del self, project
        raise OSError(f"cannot list {absolute_marker}")

    monkeypatch.setattr(FileDiscovery, "discover", failing_discover)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        root = tmp_path / "repo"
        write_clean_project(root)
        response = client.put(
            "/v1/projects/fresh/code",
            json=project_payload(root, languages=["python"]),
        )
    assert response.status_code == 200, response.text
    assert absolute_marker not in response.text
    assert "discovery_failed" in response.json()["freshness"]["reasons"]


def _raise_busy(*args: object, **kwargs: object) -> None:
    del args, kwargs
    raise sqlite3.OperationalError("database is locked")


def _request_kwargs(kind: str, root: Path) -> dict[str, Any]:
    if kind == "register":
        return {"json": project_payload(root, languages=["python"])}
    if kind == "search":
        return {"params": {"q": "announce"}}
    if kind == "symbol":
        return {"params": {"qualified_name": "pkg.services.announce"}}
    if kind == "explore":
        return {"json": {"query": "announce"}}
    return {}


@pytest.mark.parametrize(
    ("target", "method", "path", "kind"),
    [
        ("ensure", "PUT", "/v1/projects/lock/code", "register"),
        ("run", "POST", "/v1/projects/lock/code/index", "none"),
        ("run", "POST", "/v1/projects/lock/code/sync", "none"),
        ("load", "GET", "/v1/projects/lock/code/status", "none"),
        ("load", "GET", "/v1/projects/lock/code/search", "search"),
        ("load", "GET", "/v1/projects/lock/code/symbol", "symbol"),
        ("load", "GET", "/v1/projects/lock/code/callers", "symbol"),
        ("load", "GET", "/v1/projects/lock/code/callees", "symbol"),
        ("load", "GET", "/v1/projects/lock/code/impact", "symbol"),
        ("load", "POST", "/v1/projects/lock/code/explore", "explore"),
    ],
)
def test_sqlite_busy_maps_to_503_on_every_code_route(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    target: str,
    method: str,
    path: str,
    kind: str,
) -> None:
    settings = Settings(database_path=tmp_path / "busy.db", sqlite_busy_timeout_ms=1000)
    app = create_app(settings)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        root = tmp_path / "repo"
        write_clean_project(root)
        register_and_index(client, project_id="lock", root=root, languages=["python"])
        if target == "ensure":
            monkeypatch.setattr(code_uow._SqliteProjectRepository, "ensure", _raise_busy)
        elif target == "run":
            monkeypatch.setattr(code_uow._SqliteRunRepository, "list_running", _raise_busy)
        else:
            monkeypatch.setattr(SqliteCodeProjectRepository, "get_project", _raise_busy)
        response = client.request(
            method,
            path,
            **_request_kwargs(kind, root),
        )
    assert response.status_code == 503, response.text
    assert response.json() == {"detail": "memory storage is busy; retry later"}
    assert response.headers["Retry-After"] == "1"
