"""Explore unresolved-reference limit end-to-end tests (S11, R1-001)."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from code_api_support import register_and_index
from mnemora.api import create_app
from mnemora.config.settings import Settings

MAX_BYTES_HARD = 262144


@pytest.fixture
def client(tmp_settings: Settings) -> Iterator[TestClient]:
    app = create_app(tmp_settings)
    with TestClient(app, base_url="http://127.0.0.1") as test_client:
        yield test_client


def _write_unresolved_project(root: Path, *, count: int) -> None:
    (root / "pkg").mkdir(parents=True, exist_ok=True)
    (root / "pkg" / "__init__.py").write_text("", encoding="utf-8")
    calls = "\n".join(f"    external_{index:03d}()" for index in range(count))
    (root / "pkg" / "many.py").write_text(
        f"def caller():\n{calls}\n    return 1\n",
        encoding="utf-8",
    )


def _index_count(client: TestClient, tmp_settings: Settings, count: int) -> str:
    project_id = f"unresolved-{count}"
    root = tmp_settings.database_path.parent / project_id
    _write_unresolved_project(root, count=count)
    result = register_and_index(
        client,
        project_id=project_id,
        root=root,
        languages=["python"],
    )
    assert result["counts"]["unresolved"] == count
    return project_id


def test_explore_honors_requested_limit_with_truncated_total(
    client: TestClient, tmp_settings: Settings
) -> None:
    project_id = _index_count(client, tmp_settings, 450)

    response = client.post(
        f"/v1/projects/{project_id}/code/explore",
        json={"query": "caller", "unresolved_limit": 300, "max_bytes": MAX_BYTES_HARD},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    limits = body["context_limits"]
    assert len(body["unresolved_refs"]) == 300
    assert limits["unresolved_limit"] == 300
    assert limits["unresolved_effective_limit"] == 300
    assert limits["unresolved_budget_shrunk"] is False
    assert limits["unresolved_total"] == 450
    assert limits["unresolved_truncated"] is True
    assert limits["truncated"] is True
    assert limits["truncated_unresolved_refs"] is True
    assert limits["truncated_response_budget"] is False


def test_explore_limit_above_available_total_is_not_truncated(
    client: TestClient, tmp_settings: Settings
) -> None:
    project_id = _index_count(client, tmp_settings, 120)

    response = client.post(
        f"/v1/projects/{project_id}/code/explore",
        json={"query": "caller", "unresolved_limit": 500, "max_bytes": MAX_BYTES_HARD},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    limits = body["context_limits"]
    assert len(body["unresolved_refs"]) == 120
    assert limits["unresolved_limit"] == 500
    assert limits["unresolved_effective_limit"] == 500
    assert limits["unresolved_budget_shrunk"] is False
    assert limits["unresolved_total"] == 120
    assert limits["unresolved_truncated"] is False
    assert limits["truncated_unresolved_refs"] is False


def test_explore_response_budget_shrinks_unresolved_and_reports_effective_limit(
    client: TestClient, tmp_settings: Settings
) -> None:
    project_id = _index_count(client, tmp_settings, 450)

    response = client.post(
        f"/v1/projects/{project_id}/code/explore",
        json={"query": "caller", "unresolved_limit": 500, "max_bytes": 8192},
    )
    assert response.status_code == 200, response.text
    assert len(response.content) <= 8192
    body = response.json()
    limits = body["context_limits"]
    returned = len(body["unresolved_refs"])
    assert 0 < returned < 450
    assert limits["response_bytes"] <= 8192
    assert limits["unresolved_limit"] == 500
    assert limits["unresolved_effective_limit"] == returned
    assert limits["unresolved_budget_shrunk"] is True
    assert limits["unresolved_total"] == 450
    assert limits["unresolved_truncated"] is True
    assert limits["truncated_unresolved_refs"] is True
    assert limits["truncated_response_budget"] is True


def test_explore_default_unresolved_limit_is_100(
    client: TestClient, tmp_settings: Settings
) -> None:
    project_id = _index_count(client, tmp_settings, 150)

    response = client.post(
        f"/v1/projects/{project_id}/code/explore",
        json={"query": "caller", "max_bytes": MAX_BYTES_HARD},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    limits = body["context_limits"]
    assert len(body["unresolved_refs"]) == 100
    assert limits["unresolved_limit"] == 100
    assert limits["unresolved_effective_limit"] == 100
    assert limits["unresolved_budget_shrunk"] is False
    assert limits["unresolved_total"] == 150
    assert limits["unresolved_truncated"] is True
