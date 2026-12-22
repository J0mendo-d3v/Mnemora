"""HTTP tests for the read-only console API (Phase 6, D1; S1, S2)."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from capture_api_support import event_payload, post_events
from capture_support import OTHER_TENANT, insert_session
from code_api_support import register_and_index, scalar, write_clean_project
from console_api_support import (
    auth_value,
    bulk_insert_memories,
    connection,
    table_snapshot,
)
from context_engine_support import OTHER_PROJECT, add_memory, add_verdict
from memory_api_support import payload as memory_payload
from mnemora import __version__
from mnemora.api import create_app
from mnemora.code_intel.freshness import FreshnessReport, FreshnessService, FreshnessStatus
from mnemora.config.settings import Settings
from mnemora.infra.sqlite.migrations import discover_migrations
from mnemora.memory.enums import MemoryState, MemoryType

CONSOLE_PATHS = (
    "/v1/console/overview",
    "/v1/console/projects",
    "/v1/console/projects/proj-1/index",
    "/v1/console/memories",
    "/v1/console/evaluation/latest",
)


@pytest.fixture
def client(tmp_settings: Settings) -> Iterator[TestClient]:
    app = create_app(tmp_settings)
    with TestClient(app, base_url="http://127.0.0.1") as test_client:
        yield test_client


def _seed_foreign_rows(settings: Settings) -> None:
    with connection(settings) as conn:
        add_memory(
            conn,
            "console foreign tenant memory",
            state=MemoryState.ACTIVE,
            tenant_id=OTHER_TENANT,
            project_id=OTHER_PROJECT,
        )
        add_verdict(
            conn,
            "console-foreign-verdict",
            status="PROPOSED",
            tenant_id=OTHER_TENANT,
            project_id=OTHER_PROJECT,
        )
        insert_session(
            conn,
            tenant_id=OTHER_TENANT,
            project_id=OTHER_PROJECT,
            session_id="foreign-session",
        )


def test_console_endpoints_require_bearer_token(tmp_path: Path) -> None:
    token = auth_value()
    settings = Settings(
        database_path=tmp_path / "auth.db",
        sqlite_busy_timeout_ms=1000,
        api_token=token,
    )
    app = create_app(settings)
    headers = {"Authorization": f"Bearer {token}"}
    with TestClient(app, base_url="http://127.0.0.1") as client:
        for path in CONSOLE_PATHS:
            for bad_headers in (
                None,
                {"Authorization": "Bearer wrong-token"},
                {"Authorization": "Basic Zml4dHVyZQ=="},
            ):
                response = client.get(path, headers=bad_headers)
                assert response.status_code == 401, (path, response.text)
                assert response.json() == {"detail": "authentication required"}
                assert response.headers["WWW-Authenticate"] == "Bearer"

        for path in CONSOLE_PATHS:
            response = client.get(path, headers=headers)
            assert response.status_code < 500, (path, response.text)
            assert response.status_code != 401, (path, response.text)


def test_console_endpoints_reject_foreign_tenant_without_writes(
    client: TestClient, tmp_settings: Settings
) -> None:
    before = table_snapshot(tmp_settings)
    for path in CONSOLE_PATHS:
        response = client.get(path, params={"tenant_id": "other"})
        assert response.status_code == 403, (path, response.text)
        assert response.json() == {"detail": "tenant not allowed"}
    assert table_snapshot(tmp_settings) == before


def test_console_overview_reports_empty_database_without_internal_details(
    client: TestClient, tmp_settings: Settings
) -> None:
    response = client.get("/v1/console/overview")

    assert response.status_code == 200, response.text
    body = response.json()
    assert set(body) == {
        "version",
        "health",
        "readiness",
        "diagnostics",
        "memory_counts_by_state",
        "memory_counts_by_type",
        "memory_total",
        "capture_session_count",
        "pending_verdict_count",
        "last_evaluation",
    }
    assert body["version"] == __version__
    assert body["health"]["status"] == "ok"
    assert body["health"]["uptime_seconds"] >= 0.0
    assert body["readiness"] == {
        "status": "ready",
        "reason": None,
        "migrations": len(discover_migrations()),
    }
    assert body["diagnostics"] == {
        "database": "reachable",
        "migrations_applied": len(discover_migrations()),
    }
    assert body["memory_counts_by_state"] == {state.value: 0 for state in MemoryState}
    assert body["memory_counts_by_type"] == {memory_type.value: 0 for memory_type in MemoryType}
    assert body["memory_total"] == 0
    assert body["capture_session_count"] == 0
    assert body["pending_verdict_count"] == 0
    assert body["last_evaluation"] is None
    assert str(tmp_settings.database_path) not in response.text
    assert str(tmp_settings.database_path.parent) not in response.text
    assert "model_directory" not in response.text


def test_console_overview_reports_readiness_not_ready_without_paths(
    client: TestClient, tmp_settings: Settings
) -> None:
    with connection(tmp_settings) as conn:
        conn.execute(
            "DELETE FROM schema_migrations "
            "WHERE version = (SELECT MAX(version) FROM schema_migrations)"
        )

    response = client.get("/v1/console/overview")

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["readiness"] == {
        "status": "not_ready",
        "reason": "migrations",
        "migrations": None,
    }
    assert str(tmp_settings.database_path) not in response.text


def test_console_overview_counts_are_tenant_scoped(
    client: TestClient, tmp_settings: Settings
) -> None:
    with connection(tmp_settings) as conn:
        add_memory(
            conn,
            "console overview active memory",
            state=MemoryState.ACTIVE,
            project_id="proj-1",
        )
        add_memory(
            conn,
            "console overview candidate memory",
            state=MemoryState.CANDIDATE,
            project_id="proj-1",
        )
        add_verdict(conn, "console-pending", status="PROPOSED", project_id="proj-1")
        add_verdict(conn, "console-accepted", status="ACCEPTED", project_id="proj-1")
    _seed_foreign_rows(tmp_settings)
    global_response = client.post(
        "/v1/memory/ingest",
        json=memory_payload(
            project_id="*",
            memory_type="PERSONAL_GLOBAL_KNOWLEDGE",
            content="console global knowledge",
            idempotency_key="console-global-key",
        ),
    )
    assert global_response.status_code == 201, global_response.text
    captured = post_events(
        client,
        event_payload(session_id="console-session-1"),
        project_id="proj-1",
    )
    assert captured.status_code == 200, captured.text

    response = client.get("/v1/console/overview")

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["memory_counts_by_state"] == {
        "CANDIDATE": 2,
        "ACTIVE": 1,
        "UNCERTAIN": 0,
        "DEPRECATED": 0,
        "DELETED": 0,
    }
    assert body["memory_counts_by_type"] == {
        "PROJECT_MEMORY": 2,
        "PERSONAL_GLOBAL_KNOWLEDGE": 1,
        "USER_MEMORY": 0,
    }
    assert body["memory_total"] == 3
    assert body["capture_session_count"] == 1
    assert body["pending_verdict_count"] == 1
    assert body["last_evaluation"] is None


def test_console_projects_lists_sorted_counts_and_paginates(
    client: TestClient, tmp_settings: Settings
) -> None:
    with connection(tmp_settings) as conn:
        add_memory(conn, "console project memory one", project_id="alpha-mem")
        add_memory(
            conn,
            "console project memory two",
            state=MemoryState.DEPRECATED,
            project_id="alpha-mem",
        )
        add_verdict(conn, "console-project-pending", status="PROPOSED", project_id="alpha-mem")
        add_verdict(conn, "console-project-accepted", status="ACCEPTED", project_id="alpha-mem")
    _seed_foreign_rows(tmp_settings)

    root = tmp_settings.database_path.parent / "alpha-code"
    write_clean_project(root)
    register_and_index(client, project_id="alpha-code", root=root, languages=["python"])
    expected_code_files = scalar(
        tmp_settings,
        "SELECT COUNT(*) FROM code_files WHERE tenant_id = ? AND project_id = ?",
        ("default", "alpha-code"),
    )
    expected_code_symbols = scalar(
        tmp_settings,
        "SELECT COUNT(*) FROM code_symbols WHERE tenant_id = ? AND project_id = ?",
        ("default", "alpha-code"),
    )

    for index, session_id in enumerate(("console-cap-1", "console-cap-2")):
        captured = post_events(
            client,
            event_payload(session_id=session_id, seq=index),
            project_id="alpha-cap",
        )
        assert captured.status_code == 200, captured.text

    response = client.get("/v1/console/projects")

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["limit"] == 20
    assert body["offset"] == 0
    assert [item["project_id"] for item in body["results"]] == [
        "alpha-cap",
        "alpha-code",
        "alpha-mem",
    ]
    by_id = {item["project_id"]: item for item in body["results"]}
    assert by_id["alpha-mem"] == {
        "project_id": "alpha-mem",
        "memories": 2,
        "code_files": 0,
        "code_symbols": 0,
        "capture_sessions": 0,
        "pending_verdicts": 1,
    }
    assert by_id["alpha-code"] == {
        "project_id": "alpha-code",
        "memories": 0,
        "code_files": expected_code_files,
        "code_symbols": expected_code_symbols,
        "capture_sessions": 0,
        "pending_verdicts": 0,
    }
    assert by_id["alpha-cap"] == {
        "project_id": "alpha-cap",
        "memories": 0,
        "code_files": 0,
        "code_symbols": 0,
        "capture_sessions": 2,
        "pending_verdicts": 0,
    }
    assert "proj-2" not in response.text


def test_console_projects_empty_database_returns_empty_page(client: TestClient) -> None:
    response = client.get("/v1/console/projects")

    assert response.status_code == 200, response.text
    assert response.json() == {"limit": 20, "offset": 0, "results": []}


def test_console_projects_pagination_bounds_and_determinism(
    client: TestClient, tmp_settings: Settings
) -> None:
    with connection(tmp_settings) as conn:
        for project_id in ("proj-b", "proj-a", "proj-c"):
            add_memory(conn, f"memory for {project_id}", project_id=project_id)

    pages: list[list[str]] = []
    for offset in (0, 1, 2, 3):
        response = client.get("/v1/console/projects", params={"limit": 1, "offset": offset})
        assert response.status_code == 200, response.text
        assert response.json()["limit"] == 1
        assert response.json()["offset"] == offset
        pages.append([item["project_id"] for item in response.json()["results"]])
    assert pages == [["proj-a"], ["proj-b"], ["proj-c"], []]

    repeated = client.get("/v1/console/projects", params={"limit": 2, "offset": 0})
    assert repeated.status_code == 200
    assert [item["project_id"] for item in repeated.json()["results"]] == ["proj-a", "proj-b"]

    maximum = client.get("/v1/console/projects", params={"limit": 100})
    assert maximum.status_code == 200, maximum.text
    assert maximum.json()["limit"] == 100

    for params in (
        {"limit": 0},
        {"limit": 101},
        {"limit": -1},
        {"offset": -1},
        {"offset": 10001},
    ):
        response = client.get("/v1/console/projects", params=params)
        assert response.status_code == 422, (params, response.text)
        assert response.json()["detail"]


def test_console_index_unknown_and_unregistered_projects(
    client: TestClient, tmp_settings: Settings
) -> None:
    unknown = client.get("/v1/console/projects/no-such-project/index")
    assert unknown.status_code == 404
    assert unknown.json() == {"detail": "project not found"}

    with connection(tmp_settings) as conn:
        add_memory(conn, "console memory only project", project_id="mem-only")

    response = client.get("/v1/console/projects/mem-only/index")
    assert response.status_code == 200, response.text
    assert response.json() == {
        "project_id": "mem-only",
        "registered": False,
        "files": 0,
        "symbols": 0,
        "edges": 0,
        "languages": [],
        "last_indexed_at": None,
        "freshness": None,
    }


def test_console_index_reports_counts_and_existing_freshness_logic(
    client: TestClient, tmp_settings: Settings
) -> None:
    root = tmp_settings.database_path.parent / "indexed-project"
    write_clean_project(root)
    register_and_index(client, project_id="indexed", root=root, languages=["python"])
    expected_files = scalar(
        tmp_settings,
        "SELECT COUNT(*) FROM code_files WHERE tenant_id = ? AND project_id = ?",
        ("default", "indexed"),
    )
    expected_symbols = scalar(
        tmp_settings,
        "SELECT COUNT(*) FROM code_symbols WHERE tenant_id = ? AND project_id = ?",
        ("default", "indexed"),
    )
    expected_edges = scalar(
        tmp_settings,
        "SELECT COUNT(*) FROM code_edges WHERE tenant_id = ? AND project_id = ?",
        ("default", "indexed"),
    )

    response = client.get("/v1/console/projects/indexed/index")

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["project_id"] == "indexed"
    assert body["registered"] is True
    assert body["files"] == expected_files
    assert body["symbols"] == expected_symbols
    assert body["edges"] == expected_edges
    assert body["languages"] == [{"language": "python", "files": expected_files}]
    assert isinstance(body["last_indexed_at"], str)
    assert body["last_indexed_at"]
    assert body["freshness"]["status"] == "SYNCED"
    assert body["freshness"]["is_current"] is True
    assert body["freshness"]["reasons"] == []
    assert str(root) not in response.text

    (root / "pkg" / "main.py").write_text(
        'from pkg.services import announce\n\ndef main() -> str:\n    return announce("changed")\n',
        encoding="utf-8",
    )
    stale = client.get("/v1/console/projects/indexed/index")

    assert stale.status_code == 200, stale.text
    stale_body = stale.json()
    assert stale_body["freshness"]["status"] == "PENDING"
    assert stale_body["freshness"]["is_current"] is False
    assert stale_body["freshness"]["modified"] >= 1


def test_console_index_truncates_long_freshness_reasons(
    client: TestClient, tmp_settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_settings.database_path.parent / "long-reason-project"
    write_clean_project(root)
    register_and_index(client, project_id="long-reason", root=root, languages=["python"])

    def long_reason(
        self: FreshnessService, project: object, *, strict_limits: bool = False
    ) -> FreshnessReport:
        return FreshnessReport(
            status=FreshnessStatus.DEGRADED,
            reasons=("r" * 500,),
        )

    monkeypatch.setattr(FreshnessService, "check", long_reason)

    response = client.get("/v1/console/projects/long-reason/index")

    assert response.status_code == 200, response.text
    freshness = response.json()["freshness"]
    assert freshness["reasons"] == ["r" * 128]
    assert len(freshness["reasons"][0]) == 128


def test_console_index_is_tenant_scoped(client: TestClient, tmp_settings: Settings) -> None:
    with connection(tmp_settings) as conn:
        add_memory(conn, "console shared id memory", project_id="shared-id")
        conn.execute(
            """
            INSERT INTO code_projects (
                tenant_id, project_id, canonical_root, languages, extra_ignores,
                created_at, updated_at
            ) VALUES (?, ?, ?, '[]', '[]', ?, ?)
            """,
            (
                OTHER_TENANT,
                "shared-id",
                str(tmp_settings.database_path.parent / "foreign-root"),
                "2026-02-03T12:00:00+00:00",
                "2026-02-03T12:00:00+00:00",
            ),
        )
        add_memory(
            conn,
            "console foreign project memory",
            tenant_id=OTHER_TENANT,
            project_id="foreign-only",
        )

    response = client.get("/v1/console/projects/shared-id/index")
    assert response.status_code == 200, response.text
    assert response.json()["registered"] is False
    assert response.json()["files"] == 0

    foreign_only = client.get("/v1/console/projects/foreign-only/index")
    assert foreign_only.status_code == 404
    assert foreign_only.json() == {"detail": "project not found"}


def test_console_memories_filters_and_never_return_content(
    client: TestClient, tmp_settings: Settings
) -> None:
    empty = client.get("/v1/console/memories")
    assert empty.status_code == 200, empty.text
    assert empty.json() == {"limit": 20, "offset": 0, "results": []}

    long_content = ("a" * 240) + "tail-marker"
    created = client.post(
        "/v1/memory/ingest",
        json=memory_payload(
            project_id="proj-long",
            content=long_content,
            idempotency_key="console-long-key",
        ),
    )
    assert created.status_code == 201, created.text
    global_created = client.post(
        "/v1/memory/ingest",
        json=memory_payload(
            project_id="*",
            memory_type="PERSONAL_GLOBAL_KNOWLEDGE",
            content="console global list memory",
            idempotency_key="console-global-list-key",
        ),
    )
    assert global_created.status_code == 201, global_created.text
    with connection(tmp_settings) as conn:
        add_memory(
            conn, "console active list memory", state=MemoryState.ACTIVE, project_id="proj-a"
        )
        add_memory(
            conn,
            "console foreign list memory",
            tenant_id=OTHER_TENANT,
            project_id="foreign-list-project",
        )

    response = client.get(
        "/v1/console/memories",
        params={"project_id": "proj-long"},
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["limit"] == 20
    assert body["offset"] == 0
    assert len(body["results"]) == 1
    item = body["results"][0]
    assert set(item) == {
        "id",
        "type",
        "state",
        "summary",
        "confidence",
        "created_at",
        "updated_at",
        "project_id",
    }
    assert item["project_id"] == "proj-long"
    assert item["type"] == "PROJECT_MEMORY"
    assert item["state"] == "CANDIDATE"
    assert item["summary"] == long_content[:200]
    assert len(item["summary"]) <= 200
    assert "tail-marker" not in response.text
    assert "content" not in item

    by_type = client.get(
        "/v1/console/memories",
        params={"type": "PERSONAL_GLOBAL_KNOWLEDGE"},
    )
    assert by_type.status_code == 200, by_type.text
    assert [row["project_id"] for row in by_type.json()["results"]] == ["*"]

    by_state = client.get("/v1/console/memories", params={"state": "ACTIVE"})
    assert by_state.status_code == 200, by_state.text
    assert [row["project_id"] for row in by_state.json()["results"]] == ["proj-a"]

    combined = client.get(
        "/v1/console/memories",
        params={"project_id": "proj-long", "state": "CANDIDATE", "type": "PROJECT_MEMORY"},
    )
    assert combined.status_code == 200, combined.text
    assert len(combined.json()["results"]) == 1

    all_rows = client.get("/v1/console/memories")
    assert all_rows.status_code == 200, all_rows.text
    assert "foreign-list-project" not in all_rows.text

    for params in ({"state": "BOGUS"}, {"type": "BOGUS"}, {"project_id": ""}):
        invalid = client.get("/v1/console/memories", params=params)
        assert invalid.status_code == 422, (params, invalid.text)


def test_console_memories_deterministic_order_and_pagination_bounds(
    client: TestClient, tmp_settings: Settings
) -> None:
    with connection(tmp_settings) as conn:
        ids = [
            add_memory(conn, f"console order memory {index}", project_id="proj-order")
            for index in range(3)
        ]
        timestamps = {
            ids[0]: "2026-01-03T00:00:00+00:00",
            ids[1]: "2026-01-03T00:00:00+00:00",
            ids[2]: "2026-01-02T00:00:00+00:00",
        }
        for memory_id, timestamp in timestamps.items():
            conn.execute(
                "UPDATE memory_items SET updated_at = ? WHERE id = ?",
                (timestamp, memory_id),
            )
    expected = sorted(ids, key=lambda memory_id: (timestamps[memory_id], memory_id), reverse=True)

    first = client.get(
        "/v1/console/memories",
        params={"project_id": "proj-order", "limit": 2, "offset": 0},
    )
    second = client.get(
        "/v1/console/memories",
        params={"project_id": "proj-order", "limit": 2, "offset": 2},
    )
    assert first.status_code == 200, first.text
    assert second.status_code == 200, second.text
    assert [item["id"] for item in first.json()["results"]] == expected[:2]
    assert [item["id"] for item in second.json()["results"]] == expected[2:]
    repeated = client.get(
        "/v1/console/memories",
        params={"project_id": "proj-order", "limit": 2, "offset": 0},
    )
    assert repeated.json() == first.json()

    for params in (
        {"limit": 0},
        {"limit": 51},
        {"limit": -1},
        {"offset": -1},
        {"offset": 10001},
    ):
        response = client.get("/v1/console/memories", params=params)
        assert response.status_code == 422, (params, response.text)
        assert response.json()["detail"]

    maximum = client.get("/v1/console/memories", params={"limit": 50})
    assert maximum.status_code == 200, maximum.text
    assert maximum.json()["limit"] == 50


def test_console_memories_page_size_and_response_bounds(
    client: TestClient, tmp_settings: Settings
) -> None:
    ids = bulk_insert_memories(
        tmp_settings,
        tenant_id="default",
        project_id="proj-bulk",
        count=51,
    )

    page = client.get(
        "/v1/console/memories",
        params={"project_id": "proj-bulk", "limit": 50, "offset": 0},
    )
    assert page.status_code == 200, page.text
    body = page.json()
    assert len(body["results"]) == 50
    assert {item["id"] for item in body["results"]} <= set(ids)
    assert all(len(item["summary"]) <= 200 for item in body["results"])
    assert "tail-marker" not in page.text
    assert len(page.content) < 64 * 1024

    last_page = client.get(
        "/v1/console/memories",
        params={"project_id": "proj-bulk", "limit": 50, "offset": 50},
    )
    assert last_page.status_code == 200, last_page.text
    assert len(last_page.json()["results"]) == 1


def test_console_routes_are_get_only_and_reads_never_write_rows(
    client: TestClient, tmp_settings: Settings
) -> None:
    app = client.app
    document = app.openapi()
    console_routes = {
        path: set(methods)
        for path, methods in document["paths"].items()
        if path.startswith("/v1/console")
    }
    assert console_routes
    for path, methods in console_routes.items():
        assert methods == {"get"}, (path, methods)

    with connection(tmp_settings) as conn:
        add_memory(conn, "console read-only memory", project_id="proj-readonly")
        add_verdict(conn, "console-readonly-verdict", status="PROPOSED", project_id="proj-readonly")
    captured = post_events(
        client,
        event_payload(session_id="console-readonly-session"),
        project_id="proj-readonly",
    )
    assert captured.status_code == 200, captured.text
    eval_dir = tmp_settings.database_path.parent / "evaluation"
    eval_dir.mkdir(parents=True, exist_ok=True)
    (eval_dir / "evaluation-2026-02-03.json").write_text(
        '{"schema_version": 1, "generated_at": "2026-02-03T00:00:00+00:00", '
        '"summary": {"quality": {"recall": 0.9}}}',
        encoding="utf-8",
    )

    before = table_snapshot(tmp_settings)
    paths = (
        "/v1/console/overview",
        "/v1/console/projects",
        "/v1/console/projects/proj-readonly/index",
        "/v1/console/memories",
        "/v1/console/evaluation/latest",
    )
    for path in paths:
        response = client.get(path)
        assert response.status_code == 200, (path, response.text)
    assert client.post("/v1/console/overview").status_code == 405
    assert table_snapshot(tmp_settings) == before
