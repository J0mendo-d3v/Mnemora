"""HTTP tests for `GET /ready` database and migration readiness (S9; D4)."""

from __future__ import annotations

import sqlite3
from pathlib import Path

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
    with TestClient(app) as client:
        ready = client.get("/ready")
        health = client.get("/health")

    assert ready.status_code == 200, ready.text
    assert ready.json() == {
        "status": "ready",
        "migrations": len(discover_migrations()),
    }
    assert "Retry-After" not in ready.headers
    assert health.status_code == 200
    assert health.json()["status"] == "ok"


def test_ready_returns_503_when_migrations_are_not_latest(tmp_path: Path) -> None:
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

    with TestClient(app) as client:
        response = client.get("/ready")

    assert response.status_code == 503, response.text
    assert response.json() == {"status": "not_ready", "reason": "migrations"}
    assert response.headers["Retry-After"] == "1"
    assert str(tmp_path) not in response.text
    assert "Traceback" not in response.text


def test_ready_returns_503_when_database_path_is_broken(tmp_path: Path) -> None:
    settings = Settings(database_path=tmp_path / "broken.db", sqlite_busy_timeout_ms=1000)
    app = create_app(settings)
    app.state.settings = settings.model_copy(update={"database_path": tmp_path})

    with TestClient(app) as client:
        response = client.get("/ready")

    assert response.status_code == 503, response.text
    assert response.json() == {"status": "not_ready", "reason": "database"}
    assert response.headers["Retry-After"] == "1"
    assert str(tmp_path) not in response.text
    assert "unable to open" not in response.text.lower()
    assert "Traceback" not in response.text
