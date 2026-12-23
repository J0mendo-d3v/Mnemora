"""HTTP tests for `GET /ready` database and migration readiness (S9; D4)."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from capture_api_support import auth_value
from mnemora.api import create_app
from mnemora.config.settings import Settings
from mnemora.infra.sqlite.migrations import discover_migrations


def test_ready_reports_database_and_latest_migrations_without_auth(
    tmp_path: Path,
) -> None:
    settings = Settings(
        database_path=tmp_path / "ready.db",
        sqlite_busy_timeout_ms=1000,
        api_token=auth_value(),
    )
    app = create_app(settings)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        ready = client.get("/ready")
        health = client.get("/health")

    assert ready.status_code == 200, ready.text
    assert ready.json() == {
        "status": "ready",
        "migrations": len(discover_migrations()),
        "human_credential": "not configured",
    }
    assert "Retry-After" not in ready.headers
    assert health.status_code == 200
    assert health.json()["status"] == "ok"


def test_ready_returns_503_when_migrations_are_not_latest(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    settings = Settings(database_path=tmp_path / "migrations.db", sqlite_busy_timeout_ms=1000)
    app = create_app(settings)
    connection = sqlite3.connect(settings.database_path)
    try:
        connection.execute(
            "DELETE FROM schema_migrations "
            "WHERE version = (SELECT MAX(version) FROM schema_migrations)"
        )
        connection.commit()
    finally:
        connection.close()
    capsys.readouterr()

    with TestClient(app, base_url="http://127.0.0.1") as client:
        response = client.get("/ready")

    assert response.status_code == 503, response.text
    assert response.json() == {"status": "not_ready", "reason": "migrations"}
    assert response.headers["Retry-After"] == "1"
    assert str(tmp_path) not in response.text
    assert "Traceback" not in response.text
    warnings = _ready_warnings(capsys)
    assert len(warnings) == 1
    assert warnings[0]["reason"] == "migrations"
    assert warnings[0]["error_class"] == "MigrationVersionMismatchError"
    assert str(tmp_path) not in json.dumps(warnings[0])


def test_ready_returns_503_when_database_path_is_broken(tmp_path: Path) -> None:
    settings = Settings(database_path=tmp_path / "broken.db", sqlite_busy_timeout_ms=1000)
    app = create_app(settings)
    app.state.settings = settings.model_copy(update={"database_path": tmp_path})

    with TestClient(app, base_url="http://127.0.0.1") as client:
        response = client.get("/ready")

    assert response.status_code == 503, response.text
    assert response.json() == {"status": "not_ready", "reason": "database"}
    assert response.headers["Retry-After"] == "1"
    assert str(tmp_path) not in response.text
    assert "unable to open" not in response.text.lower()
    assert "Traceback" not in response.text


def _ready_warnings(capsys: pytest.CaptureFixture[str]) -> list[dict[str, Any]]:
    lines = [json.loads(line) for line in capsys.readouterr().out.splitlines() if line.strip()]
    return [item for item in lines if item.get("event") == "ready.not_ready"]


def test_ready_logs_database_failure_with_class_name_only(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    settings = Settings(database_path=tmp_path / "broken-log.db", sqlite_busy_timeout_ms=1000)
    app = create_app(settings)
    app.state.settings = settings.model_copy(update={"database_path": tmp_path})
    capsys.readouterr()

    with TestClient(app, base_url="http://127.0.0.1") as client:
        response = client.get("/ready")

    assert response.status_code == 503, response.text
    warnings = _ready_warnings(capsys)
    assert len(warnings) == 1
    payload = warnings[0]
    assert payload["level"] == "warning"
    assert payload["reason"] == "database"
    assert payload["error_class"] == "OperationalError"
    assert "message" not in payload
    assert "path" not in payload
    assert "exception" not in payload
    assert str(tmp_path) not in json.dumps(payload)


class _FailingConnection:
    def __init__(self, error: Exception) -> None:
        self.error = error
        self.closed = False

    def execute(self, sql: str, params: Any = ()) -> Any:
        del sql, params
        raise self.error

    def close(self) -> None:
        self.closed = True


def test_ready_logs_select_failure_as_database(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = Settings(database_path=tmp_path / "select.db", sqlite_busy_timeout_ms=1000)
    app = create_app(settings)
    marker = "select" + "-marker"
    connection = _FailingConnection(sqlite3.DatabaseError(marker))
    monkeypatch.setattr(
        "mnemora.api.routers.ready.connect",
        lambda *args, **kwargs: connection,
    )
    capsys.readouterr()

    with TestClient(app, base_url="http://127.0.0.1") as client:
        response = client.get("/ready")

    assert response.status_code == 503, response.text
    assert response.json() == {"status": "not_ready", "reason": "database"}
    assert connection.closed is True
    warnings = _ready_warnings(capsys)
    assert len(warnings) == 1
    assert warnings[0]["reason"] == "database"
    assert warnings[0]["error_class"] == "DatabaseError"
    assert marker not in json.dumps(warnings[0])


def test_ready_logs_unreadable_migrations_table_as_migrations(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    bad_path = tmp_path / "bad-schema.db"
    connection = sqlite3.connect(bad_path)
    try:
        connection.execute("CREATE TABLE schema_migrations (name TEXT)")
        connection.commit()
    finally:
        connection.close()
    settings = Settings(database_path=tmp_path / "good.db", sqlite_busy_timeout_ms=1000)
    app = create_app(settings)
    app.state.settings = settings.model_copy(update={"database_path": bad_path})
    capsys.readouterr()

    with TestClient(app, base_url="http://127.0.0.1") as client:
        response = client.get("/ready")

    assert response.status_code == 503, response.text
    assert response.json() == {"status": "not_ready", "reason": "migrations"}
    warnings = _ready_warnings(capsys)
    assert len(warnings) == 1
    assert warnings[0]["reason"] == "migrations"
    assert warnings[0]["error_class"] == "OperationalError"
    assert str(tmp_path) not in json.dumps(warnings[0])


def test_ready_logs_missing_migrations_table_as_migrations(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    settings = Settings(database_path=tmp_path / "empty-target.db", sqlite_busy_timeout_ms=1000)
    app = create_app(settings)
    empty_path = tmp_path / "empty.db"
    app.state.settings = settings.model_copy(update={"database_path": empty_path})
    capsys.readouterr()

    with TestClient(app, base_url="http://127.0.0.1") as client:
        response = client.get("/ready")

    assert response.status_code == 503, response.text
    assert response.json() == {"status": "not_ready", "reason": "migrations"}
    warnings = _ready_warnings(capsys)
    assert len(warnings) == 1
    assert warnings[0]["reason"] == "migrations"
    assert warnings[0]["error_class"] == "SchemaMigrationsMissingError"


def test_ready_logs_discover_failure_as_migrations(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = Settings(database_path=tmp_path / "discover.db", sqlite_busy_timeout_ms=1000)
    app = create_app(settings)
    marker = "discover" + "-marker"

    def fail_discover() -> object:
        raise RuntimeError(marker)

    monkeypatch.setattr("mnemora.api.routers.ready.discover_migrations", fail_discover)
    capsys.readouterr()

    with TestClient(app, base_url="http://127.0.0.1") as client:
        response = client.get("/ready")

    assert response.status_code == 503, response.text
    assert response.json() == {"status": "not_ready", "reason": "migrations"}
    warnings = _ready_warnings(capsys)
    assert len(warnings) == 1
    assert warnings[0]["reason"] == "migrations"
    assert warnings[0]["error_class"] == "RuntimeError"
    assert marker not in json.dumps(warnings[0])


def test_ready_rate_limits_one_warning_per_reason(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = Settings(database_path=tmp_path / "rate.db", sqlite_busy_timeout_ms=1000)
    app = create_app(settings)
    now = [0.0]
    app.state.ready_clock = lambda: now[0]
    broken_settings = settings.model_copy(update={"database_path": tmp_path})

    def fail_discover() -> object:
        raise RuntimeError("discover" + "-marker")

    capsys.readouterr()
    with TestClient(app, base_url="http://127.0.0.1") as client:
        app.state.settings = broken_settings
        assert client.get("/ready").status_code == 503
        assert client.get("/ready").status_code == 503
        app.state.settings = settings
        monkeypatch.setattr("mnemora.api.routers.ready.discover_migrations", fail_discover)
        assert client.get("/ready").status_code == 503
        assert client.get("/ready").status_code == 503
        now[0] = 29.0
        assert client.get("/ready").status_code == 503
        now[0] = 30.0
        assert client.get("/ready").status_code == 503

    warnings = _ready_warnings(capsys)
    assert [item["reason"] for item in warnings] == ["database", "migrations", "migrations"]
    assert warnings[0]["error_class"] == "OperationalError"
    assert warnings[1]["error_class"] == "RuntimeError"
    assert warnings[2]["error_class"] == "RuntimeError"
