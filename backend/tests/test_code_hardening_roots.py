"""Regression tests for dangerous roots, allowlists and walk caps (S12, D5)."""

from __future__ import annotations

import os
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from code_api_support import project_payload, scalar, write_clean_project
from mnemora.api import create_app
from mnemora.code_intel.discovery import FileDiscovery, ProjectTooLargeError
from mnemora.code_intel.filesystem import LocalFileSystem
from mnemora.code_intel.freshness import FreshnessService
from mnemora.code_intel.registration import (
    ProjectRegistration,
    ProjectRootNotAllowedError,
)
from mnemora.config.settings import Settings

SYSTEM_ROOTS = (
    "/",
    "/etc",
    "/proc",
    "/sys",
    "/dev",
    "/boot",
    "/run",
    "/var",
    "/usr",
    "/bin",
    "/sbin",
    "/lib",
    "/lib64",
    "/root",
)

SENSITIVE_HOME_DIRS = (
    ".ssh",
    ".gnupg",
    ".aws",
    ".config",
    ".local/share/mnemora",
)


@pytest.fixture
def client(tmp_settings: Settings) -> Iterator[TestClient]:
    app = create_app(tmp_settings)
    with TestClient(app, base_url="http://127.0.0.1") as test_client:
        yield test_client


def test_settings_defaults_and_colon_separated_allowed_roots(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    defaults = Settings(database_path=tmp_path / "default.db")
    assert defaults.code_allowed_roots == []
    assert defaults.code_max_files_per_project == 100000
    assert defaults.code_max_walk_entries == 500000

    first = str(tmp_path / "allowed-a")
    second = str(tmp_path / "allowed-b")
    monkeypatch.setenv("MNEMORA_CODE_ALLOWED_ROOTS", f"{first}:{second}")
    configured = Settings(database_path=tmp_path / "configured.db")
    assert configured.code_allowed_roots == [Path(first), Path(second)]


def test_registration_refuses_dangerous_roots_home_sensitive_and_database_dirs(
    tmp_path: Path,
) -> None:
    fake_home = tmp_path / "fake-home"
    fake_home.mkdir()
    project = fake_home / "project"
    project.mkdir()
    database_dir = tmp_path / "state"
    database_dir.mkdir()
    (database_dir / "project").mkdir()
    registry = ProjectRegistration(
        LocalFileSystem(),
        home_directory=fake_home,
        database_path=database_dir / "mnemora.db",
    )

    refused = (
        *SYSTEM_ROOTS,
        str(fake_home),
        str(database_dir),
        *(str(fake_home / relative) for relative in SENSITIVE_HOME_DIRS),
        str(fake_home / ".ssh" / "nested-project"),
    )
    for root in refused:
        with pytest.raises(
            ProjectRootNotAllowedError, match="project root not allowed:"
        ) as exc_info:
            registry.register(tenant_id="default", project_id="proj", root=root)
        assert root not in str(exc_info.value) or root == "/"

    allowed = registry.register(tenant_id="default", project_id="proj", root=str(project))
    assert allowed.canonical_root == str(project.resolve())
    lower_allowed = registry.register(
        tenant_id="default",
        project_id="proj",
        root=str(database_dir / "project"),
    )
    assert lower_allowed.canonical_root == str((database_dir / "project").resolve())


def test_registration_refuses_symlink_to_refused_root_and_enforces_allowlist(
    tmp_path: Path,
) -> None:
    allowed_root = tmp_path / "allowed"
    allowed_project = allowed_root / "project"
    allowed_project.mkdir(parents=True)
    outside = tmp_path / "outside"
    outside.mkdir()
    link_to_system = tmp_path / "etc-link"
    os.symlink("/etc", link_to_system)

    registry = ProjectRegistration(
        LocalFileSystem(),
        allowed_roots=(allowed_root,),
        home_directory=tmp_path / "home-never-created",
    )
    with pytest.raises(ProjectRootNotAllowedError, match="project root not allowed:"):
        registry.register(tenant_id="default", project_id="proj", root=str(link_to_system))
    with pytest.raises(ProjectRootNotAllowedError, match="project root not allowed:"):
        registry.register(tenant_id="default", project_id="proj", root=str(outside))

    link_escape = allowed_root / "escape"
    os.symlink(outside, link_escape)
    with pytest.raises(ProjectRootNotAllowedError, match="project root not allowed:"):
        registry.register(tenant_id="default", project_id="proj", root=str(link_escape))

    registered = registry.register(
        tenant_id="default", project_id="proj", root=str(allowed_project)
    )
    assert registered.canonical_root == str(allowed_project.resolve())


def test_http_put_refuses_dangerous_roots_without_echoing_paths(
    client: TestClient, tmp_settings: Settings, tmp_path: Path
) -> None:
    link_to_etc = tmp_path / "link-to-etc"
    os.symlink("/etc", link_to_etc)
    refused = (
        *SYSTEM_ROOTS,
        str(Path.home()),
        *(str(Path.home() / relative) for relative in SENSITIVE_HOME_DIRS),
        str(tmp_settings.database_path.parent),
        str(link_to_etc),
    )
    for root in refused:
        response = client.put(
            "/v1/projects/refused/code",
            json=project_payload(root, languages=["python"]),
        )
        assert response.status_code == 422, (root, response.text)
        detail = response.json()["detail"]
        assert detail.startswith("project root not allowed:"), detail
        assert root not in detail or root == "/"
        assert "Traceback" not in response.text
    assert scalar(tmp_settings, "SELECT COUNT(*) FROM code_projects") == 0


def test_http_allowlist_is_enforced(tmp_path: Path) -> None:
    allowed_root = tmp_path / "allowed"
    allowed_project = allowed_root / "project"
    allowed_project.mkdir(parents=True)
    outside = tmp_path / "outside"
    outside.mkdir()
    settings = Settings(
        database_path=tmp_path / "state" / "mnemora.db",
        sqlite_busy_timeout_ms=1000,
        code_allowed_roots=[allowed_root],
    )
    app = create_app(settings)
    with TestClient(app, base_url="http://127.0.0.1") as test_client:
        refused = test_client.put(
            "/v1/projects/proj/code",
            json=project_payload(outside, languages=["python"]),
        )
        assert refused.status_code == 422, refused.text
        assert refused.json()["detail"].startswith("project root not allowed:")
        accepted = test_client.put(
            "/v1/projects/proj/code",
            json=project_payload(allowed_project, languages=["python"]),
        )
        assert accepted.status_code == 200, accepted.text


def test_service_discovery_caps_raise_typed_project_too_large_error(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    root.mkdir()
    for index in range(4):
        (root / f"mod_{index}.py").write_text(
            f"def func_{index}():\n    return {index}\n", encoding="utf-8"
        )
    file_system = LocalFileSystem()
    registered = ProjectRegistration(file_system).register(
        tenant_id="default", project_id="proj", root=str(root)
    )

    by_walk = FileDiscovery(file_system, max_walk_entries=2)
    with pytest.raises(ProjectTooLargeError, match="walk entry limit"):
        by_walk.discover(registered)

    by_files = FileDiscovery(file_system, max_files_per_project=2)
    with pytest.raises(ProjectTooLargeError, match="source file limit"):
        by_files.discover(registered)

    bounded = FileDiscovery(file_system, max_walk_entries=100, max_files_per_project=100).discover(
        registered
    )
    assert len(bounded.files) == 4


def test_http_caps_reject_put_index_sync_and_degrade_freshness(tmp_path: Path) -> None:
    state = tmp_path / "state"
    settings = Settings(
        database_path=state / "mnemora.db",
        sqlite_busy_timeout_ms=1000,
        code_max_walk_entries=3,
        code_max_files_per_project=1,
    )
    app = create_app(settings)
    with TestClient(app, base_url="http://127.0.0.1") as test_client:
        over_cap = tmp_path / "over-cap"
        over_cap.mkdir()
        (over_cap / "a.py").write_text("def a():\n    return 1\n", encoding="utf-8")
        (over_cap / "b.py").write_text("def b():\n    return 2\n", encoding="utf-8")
        put_refused = test_client.put(
            "/v1/projects/over/code",
            json=project_payload(over_cap, languages=["python"]),
        )
        assert put_refused.status_code == 422, put_refused.text
        assert scalar(settings, "SELECT COUNT(*) FROM code_projects") == 0

        root = tmp_path / "project"
        root.mkdir()
        (root / "a.py").write_text("def alpha():\n    return 1\n", encoding="utf-8")
        registered = test_client.put(
            "/v1/projects/capped/code",
            json=project_payload(root, languages=["python"]),
        )
        assert registered.status_code == 200, registered.text
        (root / "b.py").write_text("def beta():\n    return 2\n", encoding="utf-8")

        for endpoint in ("index", "sync"):
            refused = test_client.post(f"/v1/projects/capped/code/{endpoint}")
            assert refused.status_code == 422, (endpoint, refused.text)
            assert set(refused.json()) == {"detail"}
            assert "too large" in refused.json()["detail"]

        status = test_client.get("/v1/projects/capped/code/status")
        assert status.status_code == 200, status.text
        assert status.json()["freshness"]["status"] == "DEGRADED"
        assert "walk_limit_exceeded" in status.json()["freshness"]["reasons"]

        search = test_client.get("/v1/projects/capped/code/search", params={"q": "alpha"})
        assert search.status_code == 200, search.text
        assert search.json()["freshness"]["status"] == "DEGRADED"
        assert "walk_limit_exceeded" in search.json()["freshness"]["reasons"]

        explore = test_client.post("/v1/projects/capped/code/explore", json={"query": "alpha"})
        assert explore.status_code == 200, explore.text
        assert explore.json()["freshness"]["status"] == "DEGRADED"
        assert "walk_limit_exceeded" in explore.json()["freshness"]["reasons"]


def test_service_freshness_reports_walk_limit_exceeded_degraded(tmp_path: Path) -> None:
    from code_index_support import open_database, register_project

    root = tmp_path / "repo"
    write_clean_project(root)
    registered = register_project(root, project_id="proj", languages=("python",))
    from mnemora.infra.sqlite.code_uow import SqliteCodeUnitOfWork

    connection = open_database(tmp_path / "index.db")
    try:
        discovery = FileDiscovery(LocalFileSystem(), max_walk_entries=1)
        capped = FreshnessService(
            file_system=LocalFileSystem(),
            repository=SqliteCodeUnitOfWork(connection),
            discovery=discovery,
        )
        report = capped.check(registered)
        assert report.status.value == "DEGRADED"
        assert "walk_limit_exceeded" in report.reasons
    finally:
        connection.close()
