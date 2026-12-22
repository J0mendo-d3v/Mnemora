"""Cost and failure-resilience tests for the console overview (Phase 6, D1; S1)."""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

import mnemora.api.routers.console as console_router
import mnemora.infra.sqlite.console_queries as console_queries
from console_api_support import connection
from context_engine_support import add_memory, add_verdict
from mnemora.api import create_app
from mnemora.config.settings import Settings
from mnemora.infra.sqlite.console_queries import SqliteConsoleQueries
from mnemora.infra.sqlite.migrations import discover_migrations
from mnemora.memory.enums import MemoryState


@pytest.fixture
def client(tmp_settings: Settings) -> Iterator[TestClient]:
    app = create_app(tmp_settings)
    with TestClient(app, base_url="http://127.0.0.1") as test_client:
        yield test_client


def test_console_overview_does_not_invoke_expensive_diagnostics_per_request(
    client: TestClient, tmp_settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = {"manifest": 0, "vector": 0, "diagnostics": 0}
    statements: list[str] = []
    original_connect = console_router.connect

    def traced_connect(*args: object, **kwargs: object) -> object:
        connection = original_connect(*args, **kwargs)
        connection.set_trace_callback(statements.append)
        return connection

    def count_manifest() -> bool:
        calls["manifest"] += 1
        return False

    def count_vector() -> bool:
        calls["vector"] += 1
        return False

    original_diagnostics = getattr(SqliteConsoleQueries, "diagnostics", None)

    def count_diagnostics(self: SqliteConsoleQueries) -> object:
        calls["diagnostics"] += 1
        if original_diagnostics is None:
            raise AssertionError("expensive diagnostics path invoked")
        return original_diagnostics(self)

    monkeypatch.setattr(console_queries, "_manifest_verified", count_manifest, raising=False)
    monkeypatch.setattr(console_queries, "_vector_extension_available", count_vector, raising=False)
    monkeypatch.setattr(SqliteConsoleQueries, "diagnostics", count_diagnostics, raising=False)
    monkeypatch.setattr(console_router, "connect", traced_connect)

    with connection(tmp_settings) as conn:
        add_memory(conn, "overview cost memory", state=MemoryState.ACTIVE, project_id="proj-cost")
        add_verdict(conn, "overview-cost-verdict", status="PROPOSED", project_id="proj-cost")

    for _ in range(5):
        response = client.get("/v1/console/overview")
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["diagnostics"] == {
            "database": "reachable",
            "migrations_applied": len(discover_migrations()),
        }
        assert body["memory_total"] == 1
        assert body["pending_verdict_count"] == 1

    assert calls["diagnostics"] <= 1
    assert calls["manifest"] <= 1
    assert calls["vector"] <= 1
    lowered = [statement.lower() for statement in statements]
    assert statements
    assert not any("integrity_check" in statement for statement in lowered)
    assert not any("quick_check" in statement for statement in lowered)


def test_console_overview_remains_correct_when_diagnostics_and_readiness_fail(
    client: TestClient, tmp_settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    with connection(tmp_settings) as conn:
        add_memory(
            conn,
            "overview failure memory",
            state=MemoryState.ACTIVE,
            project_id="proj-fail",
        )
        add_verdict(conn, "overview-failure-verdict", status="PROPOSED", project_id="proj-fail")

    def fail_diagnostics(self: object) -> object:
        raise RuntimeError("diagnostics unavailable")

    def fail_connection(_settings: Settings) -> object:
        raise OSError("database unavailable")

    monkeypatch.setattr(
        SqliteConsoleQueries, "overview_diagnostics", fail_diagnostics, raising=False
    )
    monkeypatch.setattr(console_router, "_open_ready_connection", fail_connection)

    response = client.get("/v1/console/overview")

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["readiness"] == {"status": "not_ready", "reason": "database", "migrations": None}
    assert body["diagnostics"] is None
    assert body["health"]["status"] == "ok"
    assert body["memory_counts_by_state"]["ACTIVE"] == 1
    assert body["memory_total"] == 1
    assert body["pending_verdict_count"] == 1
