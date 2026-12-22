"""Readiness failure classification and log-throttle key tests (S9; D4)."""

from __future__ import annotations

import json
import sqlite3
from typing import Any

import pytest
from fastapi.testclient import TestClient

from mnemora.api import create_app
from mnemora.api.routers.ready import (
    MigrationVersionMismatchError,
    SchemaMigrationsMissingError,
)
from mnemora.config.settings import Settings


def _ready_warnings(capsys: pytest.CaptureFixture[str]) -> list[dict[str, Any]]:
    lines = [json.loads(line) for line in capsys.readouterr().out.splitlines() if line.strip()]
    return [item for item in lines if item.get("event") == "ready.not_ready"]


@pytest.mark.parametrize(
    ("error", "error_class"),
    [
        (sqlite3.OperationalError("database is locked: marker-locked"), "OperationalError"),
        (sqlite3.OperationalError("table is locked: marker-table"), "OperationalError"),
        (sqlite3.DatabaseError("disk I/O error: marker-io"), "DatabaseError"),
    ],
)
def test_ready_classifies_read_migration_failures_as_database(
    tmp_path: Any,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    error: Exception,
    error_class: str,
) -> None:
    settings = Settings(database_path=tmp_path / "busy.db", sqlite_busy_timeout_ms=1000)
    app = create_app(settings)

    def fail_read(connection: object) -> object:
        del connection
        raise error

    monkeypatch.setattr("mnemora.api.routers.ready.read_migration_state", fail_read)
    capsys.readouterr()

    with TestClient(app, base_url="http://127.0.0.1") as client:
        response = client.get("/ready")

    assert response.status_code == 503, response.text
    assert response.json() == {"status": "not_ready", "reason": "database"}
    assert response.headers["Retry-After"] == "1"
    assert "marker-" not in response.text
    warnings = _ready_warnings(capsys)
    assert len(warnings) == 1
    assert warnings[0]["reason"] == "database"
    assert warnings[0]["error_class"] == error_class
    assert "marker-" not in json.dumps(warnings[0])


@pytest.mark.parametrize(
    ("error", "error_class"),
    [
        (SchemaMigrationsMissingError("missing-marker"), "SchemaMigrationsMissingError"),
        (MigrationVersionMismatchError("mismatch-marker"), "MigrationVersionMismatchError"),
    ],
)
def test_ready_classifies_missing_or_mismatched_state_as_migrations(
    tmp_path: Any,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    error: Exception,
    error_class: str,
) -> None:
    settings = Settings(database_path=tmp_path / "migrations.db", sqlite_busy_timeout_ms=1000)
    app = create_app(settings)

    def fail_read(connection: object) -> object:
        del connection
        raise error

    monkeypatch.setattr("mnemora.api.routers.ready.read_migration_state", fail_read)
    capsys.readouterr()

    with TestClient(app, base_url="http://127.0.0.1") as client:
        response = client.get("/ready")

    assert response.status_code == 503, response.text
    assert response.json() == {"status": "not_ready", "reason": "migrations"}
    assert "marker" not in response.text
    warnings = _ready_warnings(capsys)
    assert len(warnings) == 1
    assert warnings[0]["reason"] == "migrations"
    assert warnings[0]["error_class"] == error_class
    assert "marker" not in json.dumps(warnings[0])


def test_ready_log_throttle_keys_on_reason_and_error_class(
    tmp_path: Any,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = Settings(database_path=tmp_path / "throttle.db", sqlite_busy_timeout_ms=1000)
    app = create_app(settings)
    now = [0.0]
    app.state.ready_clock = lambda: now[0]
    errors: list[Exception] = [
        sqlite3.OperationalError("database is locked"),
        sqlite3.DatabaseError("disk I/O error"),
        sqlite3.OperationalError("database is locked"),
        sqlite3.OperationalError("database is locked"),
    ]

    def fail_read(connection: object) -> object:
        del connection
        raise errors.pop(0)

    monkeypatch.setattr("mnemora.api.routers.ready.read_migration_state", fail_read)
    capsys.readouterr()

    with TestClient(app, base_url="http://127.0.0.1") as client:
        assert client.get("/ready").status_code == 503
        assert client.get("/ready").status_code == 503
        assert client.get("/ready").status_code == 503
        now[0] = 29.0
        assert client.get("/ready").status_code == 503

    warnings = _ready_warnings(capsys)
    assert [item["reason"] for item in warnings] == ["database", "database"]
    assert [item["error_class"] for item in warnings] == [
        "OperationalError",
        "DatabaseError",
    ]
