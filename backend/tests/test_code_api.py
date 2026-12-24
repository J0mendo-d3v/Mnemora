"""HTTP tests for project registration, index/sync/status lifecycle (S13, D5, D8)."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from code_api_support import (
    CODE_TABLES,
    connection,
    materialize,
    project_payload,
    register_and_index,
    scalar,
    seed_running_run,
    table_snapshot,
    write_clean_project,
)
from mnemora.api import create_app
from mnemora.config.settings import Settings


@pytest.fixture
def client(tmp_settings: Settings) -> Iterator[TestClient]:
    app = create_app(tmp_settings)
    with TestClient(app, base_url="http://127.0.0.1") as test_client:
        yield test_client


def test_put_project_registers_canonicalizes_updates_and_validates(
    client: TestClient, tmp_settings: Settings
) -> None:
    root = tmp_settings.database_path.parent / "project"
    write_clean_project(root)
    alias = tmp_settings.database_path.parent / "alias"
    alias.symlink_to(root, target_is_directory=True)

    registered = client.put(
        "/v1/projects/proj/code",
        json=project_payload(alias, languages=["python", "python"]),
    )
    assert registered.status_code == 200
    body = registered.json()
    assert body["tenant_id"] == "default"
    assert body["project_id"] == "proj"
    assert body["canonical_root"] == str(root.resolve())
    assert body["languages"] == ["python"]
    assert body["extra_ignores"] == []
    assert "freshness" in body

    updated = client.put(
        "/v1/projects/proj/code",
        json=project_payload(
            root,
            languages=["python", "typescript"],
            extra_ignores=["generated/**", "snapshots/"],
        ),
    )
    assert updated.status_code == 200
    assert updated.json()["languages"] == ["python", "typescript"]
    assert updated.json()["extra_ignores"] == ["generated/**", "snapshots/"]
    assert scalar(tmp_settings, "SELECT COUNT(*) FROM code_projects") == 1

    before = table_snapshot(tmp_settings, CODE_TABLES)
    not_dir = tmp_settings.database_path.parent / "file.py"
    not_dir.write_text("x = 1\n", encoding="utf-8")
    invalid_bodies: list[dict[str, Any]] = [
        {},
        project_payload(""),
        project_payload(tmp_settings.database_path.parent / "missing"),
        project_payload(not_dir),
        project_payload(root, languages=["cobol"]),
        project_payload(root, extra_ignores=[""]),
    ]
    for payload in invalid_bodies:
        response = client.put("/v1/projects/proj/code", json=payload)
        assert response.status_code == 422, payload
        assert set(response.json()) == {"detail"}
        assert isinstance(response.json()["detail"], str)
    assert table_snapshot(tmp_settings, CODE_TABLES) == before

    missing_root = client.put("/v1/projects/proj/code", json={})
    assert missing_root.status_code == 422
    assert set(missing_root.json()) == {"detail"}


@pytest.mark.parametrize("project", ["python_project", "typescript_project"])
def test_index_returns_run_result_counts_and_matches_manifest(
    client: TestClient, tmp_settings: Settings, project: str
) -> None:
    root = materialize(project, tmp_settings.database_path.parent)
    manifest_response = client.put(
        f"/v1/projects/{project}/code",
        json=project_payload(root, languages=None),
    )
    assert manifest_response.status_code == 200
    # Re-register with the manifest languages so discovery enables every grammar.
    from code_corpus_support import expected_manifest

    manifest = expected_manifest(project)
    response = client.put(
        f"/v1/projects/{project}/code",
        json=project_payload(root, languages=list(manifest["languages"])),
    )
    assert response.status_code == 200

    status_before = client.get(f"/v1/projects/{project}/code/status")
    assert status_before.status_code == 200
    assert status_before.json()["last_run"] is None
    assert status_before.json()["freshness"]["status"] == "PENDING"

    indexed = client.post(f"/v1/projects/{project}/code/index")
    assert indexed.status_code == 200
    body = indexed.json()
    assert body["kind"] == "index"
    assert body["status"] == "PARTIAL"
    assert body["tenant_id"] == "default"
    assert body["project_id"] == project
    counts = body["counts"]
    expected_files = {item["file"] for item in manifest["symbols"]} | {
        item["file"] for item in manifest["errors"]
    }
    assert counts["discovered"] == len(expected_files)
    assert counts["created"] == len(expected_files)
    assert counts["modified"] == 0
    assert counts["deleted"] == 0
    assert counts["moved"] == 0
    assert counts["errors"] == len(manifest["errors"])
    assert counts["symbols"] == len(manifest["symbols"])
    assert counts["edges"] == len(manifest["resolved_edges"])
    assert counts["unresolved"] == len(manifest["unresolved_refs"])
    assert {(item["path"], item["status"]) for item in body["error_files"]} == {
        (item["file"], item["status"]) for item in manifest["errors"]
    }
    assert body["error_summary"]
    assert body["freshness"]["status"] == "DEGRADED"
    assert body["freshness"]["last_run"]["status"] == "PARTIAL"

    status = client.get(f"/v1/projects/{project}/code/status")
    assert status.status_code == 200
    status_body = status.json()
    assert status_body["last_run"]["run_id"] == body["run_id"]
    assert status_body["freshness"]["last_run"]["run_id"] == body["run_id"]
    assert status_body["freshness"]["parse_errors"] == len(manifest["errors"])
    assert status_body["canonical_root"] == str(root.resolve())


def test_sync_reports_changed_file_counts_and_status_lifecycle(
    client: TestClient, tmp_settings: Settings
) -> None:
    root = tmp_settings.database_path.parent / "clean"
    write_clean_project(root)
    indexed = register_and_index(client, project_id="clean", root=root, languages=["python"])
    assert indexed["status"] == "SUCCEEDED"

    status = client.get("/v1/projects/clean/code/status")
    assert status.status_code == 200
    assert status.json()["freshness"]["status"] == "SYNCED"
    assert status.json()["last_run"]["kind"] == "index"

    sources = root / "pkg" / "services.py"
    sources.write_text(
        sources.read_text(encoding="utf-8") + "\ndef extra_helper():\n    return 1\n",
        encoding="utf-8",
    )
    pending = client.get("/v1/projects/clean/code/status")
    assert pending.json()["freshness"]["status"] == "PENDING"
    assert pending.json()["freshness"]["modified"] == 1

    synced = client.post("/v1/projects/clean/code/sync")
    assert synced.status_code == 200
    sync_body = synced.json()
    assert sync_body["kind"] == "sync"
    assert sync_body["status"] == "SUCCEEDED"
    assert sync_body["counts"]["modified"] == 1
    assert sync_body["counts"]["created"] == 0
    assert sync_body["counts"]["deleted"] == 0
    assert sync_body["freshness"]["status"] == "SYNCED"

    status_after = client.get("/v1/projects/clean/code/status")
    assert status_after.json()["freshness"]["status"] == "SYNCED"
    assert status_after.json()["last_run"]["kind"] == "sync"


def test_index_and_sync_unknown_project_returns_404(
    client: TestClient, tmp_settings: Settings
) -> None:
    for method, endpoint in (("post", "index"), ("post", "sync")):
        response = getattr(client, method)(f"/v1/projects/missing/code/{endpoint}")
        assert response.status_code == 404
        assert response.json() == {"detail": "project not found"}

    status = client.get("/v1/projects/missing/code/status")
    assert status.status_code == 404
    assert status.json() == {"detail": "project not found"}


def test_busy_run_returns_409_and_leaves_database_unchanged(
    client: TestClient, tmp_settings: Settings
) -> None:
    root = tmp_settings.database_path.parent / "clean"
    write_clean_project(root)
    register_and_index(client, project_id="clean", root=root, languages=["python"])
    seed_running_run(tmp_settings, tenant_id="default", project_id="clean")
    before = table_snapshot(tmp_settings, CODE_TABLES)

    busy = client.post("/v1/projects/clean/code/sync")
    assert busy.status_code == 409
    body = busy.json()
    assert set(body) == {"detail"}
    assert "already active" in body["detail"]
    assert table_snapshot(tmp_settings, CODE_TABLES) == before


def test_unlistable_authorized_root_returns_typed_error(
    client: TestClient, tmp_settings: Settings
) -> None:
    root = tmp_settings.database_path.parent / "clean"
    write_clean_project(root)
    register_and_index(client, project_id="clean", root=root, languages=["python"])
    moved = tmp_settings.database_path.parent / "moved"
    root.rename(moved)

    for endpoint in ("index", "sync"):
        response = client.post(f"/v1/projects/clean/code/{endpoint}")
        assert response.status_code == 422, endpoint
        assert set(response.json()) == {"detail"}
        assert "cannot be listed" in response.json()["detail"]

    status = client.get("/v1/projects/clean/code/status")
    assert status.status_code == 200
    assert status.json()["freshness"]["status"] == "DEGRADED"


def test_database_lock_returns_503_retry_after_and_writes_nothing(tmp_path: Path) -> None:
    settings = Settings(
        database_path=tmp_path / "locked.db",
        sqlite_busy_timeout_ms=10,
    )
    app = create_app(settings)
    with TestClient(app, base_url="http://127.0.0.1") as test_client:
        root = tmp_path / "clean"
        write_clean_project(root)
        register_and_index(test_client, project_id="clean", root=root, languages=["python"])
        before = table_snapshot(settings, CODE_TABLES)

        with connection(settings) as holder:
            holder.execute("BEGIN IMMEDIATE")
            update = test_client.put(
                "/v1/projects/clean/code",
                json=project_payload(root, languages=["python"], extra_ignores=["x/**"]),
            )
            sync = test_client.post("/v1/projects/clean/code/sync")

        for response in (update, sync):
            assert response.status_code == 503
            assert response.json() == {"detail": "memory storage is busy; retry later"}
            assert response.headers["Retry-After"] == "1"
        assert table_snapshot(settings, CODE_TABLES) == before
