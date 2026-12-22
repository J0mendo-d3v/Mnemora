"""Regression tests for POSIX names, discovery skips and generic API errors (S12, S13)."""

from __future__ import annotations

import os
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from code_api_support import project_payload, scalar, write_clean_project
from mnemora.api import create_app
from mnemora.code_intel.discovery import FileDiscovery, SkipReason
from mnemora.code_intel.filesystem import LocalFileSystem
from mnemora.code_intel.freshness import FreshnessService
from mnemora.code_intel.registration import ProjectRegistration
from mnemora.config.settings import Settings


@pytest.fixture
def client(tmp_settings: Settings) -> Iterator[TestClient]:
    app = create_app(tmp_settings)
    with TestClient(app, base_url="http://127.0.0.1") as test_client:
        yield test_client


def test_put_and_index_accept_backslash_space_unicode_and_dash_names(
    client: TestClient, tmp_settings: Settings
) -> None:
    root = tmp_settings.database_path.parent / "weird-names"
    files = {
        "weird\\x2ddir/inner.py": "def backslash_helper():\n    return 1\n",
        "with space/mod one.py": "def spaced_helper():\n    return 2\n",
        "uni-ñ/módulo.py": "def unicode_helper():\n    return 3\n",
        "-dash-dir/inside.py": "def dash_dir_helper():\n    return 4\n",
        "-leading-dash.py": "def leading_dash_helper():\n    return 5\n",
    }
    for relative, content in files.items():
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")

    registered = client.put(
        "/v1/projects/weird/code",
        json=project_payload(root, languages=["python"]),
    )
    assert registered.status_code == 200, registered.text
    assert registered.json()["canonical_root"] == str(root.resolve())

    indexed = client.post("/v1/projects/weird/code/index")
    assert indexed.status_code == 200, indexed.text
    body = indexed.json()
    assert body["status"] == "SUCCEEDED"
    assert body["counts"]["errors"] == 0
    assert body["counts"]["discovered"] == len(files)

    expected_symbols = {
        "backslash_helper": "weird\\x2ddir/inner.py",
        "spaced_helper": "with space/mod one.py",
        "unicode_helper": "uni-ñ/módulo.py",
        "dash_dir_helper": "-dash-dir/inside.py",
        "leading_dash_helper": "-leading-dash.py",
    }
    for name, relative_path in expected_symbols.items():
        search = client.get(
            "/v1/projects/weird/code/search",
            params={"q": name, "kind": "function", "limit": 10},
        )
        assert search.status_code == 200, search.text
        matches = [
            item
            for item in search.json()["results"]
            if item["name"] == name and item["file_path"] == relative_path
        ]
        assert matches, (name, search.json()["results"])


@pytest.mark.skipif(os.name != "posix", reason="requires POSIX byte filenames")
def test_discovery_and_index_skip_undecodable_name_without_raising(
    client: TestClient, tmp_settings: Settings
) -> None:
    root = tmp_settings.database_path.parent / "invalid-name"
    root.mkdir()
    (root / "good.py").write_text("def good_symbol():\n    return 1\n", encoding="utf-8")
    bad_path = os.path.join(os.fsencode(str(root)), b"bad-\xff.py")
    with open(bad_path, "wb") as handle:
        handle.write(b"def bad_symbol():\n    return 2\n")

    assert SkipReason.INVALID_NAME.value == "invalid_name"
    registered = client.put(
        "/v1/projects/invalid/code",
        json=project_payload(root, languages=["python"]),
    )
    assert registered.status_code == 200, registered.text
    indexed = client.post("/v1/projects/invalid/code/index")
    assert indexed.status_code == 200, indexed.text
    body = indexed.json()
    skipped_reasons = [entry["reason"] for entry in body["skipped"]]
    assert "invalid_name" in skipped_reasons
    assert body["counts"]["discovered"] == 1

    search = client.get("/v1/projects/invalid/code/search", params={"q": "good_symbol"})
    assert search.status_code == 200
    assert [item["file_path"] for item in search.json()["results"]] == ["good.py"]


def test_service_discovery_accepts_backslash_directory_and_skips_invalid_name(
    tmp_path: Path,
) -> None:
    root = tmp_path / "repo"
    weird = root / "weird\\x2ddir"
    weird.mkdir(parents=True)
    (weird / "inner.py").write_text("def inner():\n    return 1\n", encoding="utf-8")
    file_system = LocalFileSystem()
    registered = ProjectRegistration(file_system).register(
        tenant_id="default", project_id="proj", root=str(root)
    )
    result = FileDiscovery(file_system).discover(registered)
    assert [item.relative_path for item in result.files] == ["weird\\x2ddir/inner.py"]


def test_put_is_atomic_and_returns_generic_500_on_unexpected_failure(
    client: TestClient, tmp_settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_settings.database_path.parent / "atomic"
    write_clean_project(root)
    marker = "/secret/path/DO_NOT_LEAK_MARKER"
    body_marker = "DO_NOT_LEAK_BODY"

    def failing_check(self: FreshnessService, project: object, **kwargs: object) -> object:
        del self, project, kwargs
        raise RuntimeError(f"{marker} {body_marker}")

    monkeypatch.setattr(FreshnessService, "check", failing_check)
    response = client.put(
        "/v1/projects/atomic/code",
        json=project_payload(root, languages=["python"]),
    )
    assert response.status_code == 500, response.text
    assert response.json() == {"detail": "internal error"}
    assert marker not in response.text
    assert body_marker not in response.text
    assert "Traceback" not in response.text
    assert scalar(tmp_settings, "SELECT COUNT(*) FROM code_projects") == 0


def test_code_endpoints_map_unexpected_exceptions_to_generic_500(
    client: TestClient, tmp_settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_settings.database_path.parent / "generic-errors"
    write_clean_project(root)
    registered = client.put(
        "/v1/projects/generic/code",
        json=project_payload(root, languages=["python"]),
    )
    assert registered.status_code == 200, registered.text

    marker = "UNEXPECTED_SECRET_CONTENT_9876"

    def failing_check(self: FreshnessService, project: object, **kwargs: object) -> object:
        del self, project, kwargs
        raise RuntimeError(marker)

    monkeypatch.setattr(FreshnessService, "check", failing_check)
    for response in (
        client.get("/v1/projects/generic/code/status"),
        client.get("/v1/projects/generic/code/search", params={"q": "User"}),
    ):
        assert response.status_code == 500, response.text
        assert response.json() == {"detail": "internal error"}
        assert marker not in response.text
        assert "Traceback" not in response.text
