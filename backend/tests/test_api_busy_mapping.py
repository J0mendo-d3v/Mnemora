"""Real SQLite lock mapping tests for the Phase 4 API routes (R3-003)."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from advisor_api_support import context_payload, evaluate_payload
from mnemora.api import create_app
from mnemora.config.settings import Settings

BUSY_DETAIL = "memory storage is busy; retry later"


@contextmanager
def _hold_write_lock(settings: Settings, *, exclusive: bool) -> Iterator[None]:
    connection = sqlite3.connect(settings.database_path, isolation_level=None, timeout=0.05)
    try:
        if exclusive:
            connection.execute("PRAGMA locking_mode = EXCLUSIVE")
        connection.execute("BEGIN IMMEDIATE")
        yield
    finally:
        with suppress(sqlite3.OperationalError):
            connection.execute("ROLLBACK")
        with suppress(sqlite3.OperationalError):
            connection.execute("PRAGMA locking_mode = NORMAL")
        connection.close()


def _request_after_lock(client: TestClient, kind: str, verdict_id: str | None):
    if kind == "evaluate":
        return client.post("/v1/advisor/evaluate", json=evaluate_payload())
    if kind == "decision":
        assert verdict_id is not None
        return client.post(
            f"/v1/advisor/verdicts/{verdict_id}/decision",
            params={"project_id": "proj-1"},
            json={"outcome": "ACCEPT"},
        )
    if kind == "profile_put":
        return client.put("/v1/projects/proj-1/profile", json={})
    if kind == "verdict_list":
        return client.get("/v1/advisor/verdicts", params={"project_id": "proj-1"})
    return client.post("/v1/context/build", json=context_payload())


@pytest.mark.parametrize(
    ("kind", "exclusive"),
    [
        ("evaluate", False),
        ("decision", False),
        ("profile_put", False),
        ("verdict_list", True),
        ("context_build", True),
    ],
)
def test_real_sqlite_lock_returns_503_with_retry_after(
    tmp_path: Path, kind: str, exclusive: bool
) -> None:
    settings = Settings(database_path=tmp_path / "lock.db", sqlite_busy_timeout_ms=50)
    app = create_app(settings)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        verdict_id: str | None = None
        if kind == "decision":
            evaluated = client.post("/v1/advisor/evaluate", json=evaluate_payload())
            assert evaluated.status_code == 200, evaluated.text
            verdict_id = evaluated.json()["verdict_id"]
        with _hold_write_lock(settings, exclusive=exclusive):
            response = _request_after_lock(client, kind, verdict_id)

    assert response.status_code == 503, response.text
    assert response.json() == {"detail": BUSY_DETAIL}
    assert response.headers["Retry-After"] == "1"


def test_non_busy_operational_error_stays_generic_500(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = Settings(database_path=tmp_path / "other.db", sqlite_busy_timeout_ms=50)
    app = create_app(settings)

    def fail_list(self: object, **kwargs: object) -> object:
        del self, kwargs
        raise sqlite3.OperationalError("no such column: missing_column")

    monkeypatch.setattr(
        "mnemora.infra.sqlite.advisor_verdicts.SqliteAdvisorVerdictRepository.list_for_project",
        fail_list,
    )
    with TestClient(app, base_url="http://127.0.0.1") as client:
        response = client.get("/v1/advisor/verdicts", params={"project_id": "proj-1"})

    assert response.status_code == 500, response.text
    assert response.json() == {"detail": "internal error"}
    assert "Retry-After" not in response.headers
