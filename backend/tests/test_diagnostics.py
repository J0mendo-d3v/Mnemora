"""Contract tests for the `/diagnostics` endpoint and startup migrations."""

import sqlite3
from pathlib import Path

from fastapi.testclient import TestClient

from mnemora.api import create_app
from mnemora.config.settings import Settings
from mnemora.infra.sqlite.connection import connect


def test_diagnostics_endpoint_reports_sqlite_state(tmp_settings: Settings) -> None:
    app = create_app(tmp_settings)

    with TestClient(app) as client:
        response = client.get("/diagnostics")

    assert response.status_code == 200
    body = response.json()
    assert body["sqlite_version"] == sqlite3.sqlite_version
    assert body["journal_mode"] == "wal"
    assert body["foreign_keys"] is True
    assert body["busy_timeout_ms"] == tmp_settings.sqlite_busy_timeout_ms
    assert body["integrity_check"] == "ok"
    assert body["migrations"]["applied"] >= 1
    assert body["migrations"]["latest_version"] >= 1
    assert body["migrations"]["latest_name"]
    assert body["fts5_available"] is True
    assert isinstance(body["vector_extension_available"], bool)
    if body["vector_extension_available"]:
        assert body["vector_version"]


def test_app_startup_applies_migrations_to_settings_database(tmp_path: Path) -> None:
    settings = Settings(
        database_path=tmp_path / "fresh" / "nested" / "mnemora.db",
        sqlite_busy_timeout_ms=1000,
    )

    create_app(settings)

    assert settings.database_path.is_file()
    connection = connect(settings.database_path, busy_timeout_ms=1000)
    try:
        versions = [
            row[0]
            for row in connection.execute("SELECT version FROM schema_migrations ORDER BY version")
        ]
    finally:
        connection.close()
    assert versions == [1, 2, 3, 4, 5, 6, 7, 8]
