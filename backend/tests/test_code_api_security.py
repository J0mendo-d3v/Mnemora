"""HTTP security and isolation tests for code intelligence (S12, S13, D5)."""

from __future__ import annotations

import os
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from code_api_support import (
    materialize,
    register_and_index,
    setup_corpus,
    symbol_id_for,
    write_clean_project,
)
from mnemora.api import create_app
from mnemora.config.settings import Settings


@pytest.fixture
def client(tmp_settings: Settings) -> Iterator[TestClient]:
    app = create_app(tmp_settings)
    with TestClient(app, base_url="http://127.0.0.1") as test_client:
        yield test_client


def test_secret_named_files_and_user_content_never_leak_in_search_or_status(
    client: TestClient, tmp_settings: Settings
) -> None:
    root = tmp_settings.database_path.parent / "marked"
    write_clean_project(root)
    body_marker = "BODY_MARKER_ALPHA_9"
    (root / "pkg" / "marked.py").write_text(
        f'def marked():\n    marker = "{body_marker}"\n    return marker\n',
        encoding="utf-8",
    )
    outside = tmp_settings.database_path.parent / "outside_secret.py"
    outside_marker = "OUTSIDE_MARKER_OMEGA_7"
    outside.write_text(
        f"def outside_secret():\n    return '{outside_marker}'\n",
        encoding="utf-8",
    )
    os.symlink(outside, root / "outside_link.py")
    (root / ".env").write_text("API_TOKEN=fixture-secret-token-value\n", encoding="utf-8")
    (root / "secrets").mkdir()
    (root / "secrets" / "auth.json").write_text(
        '{"token": "fixture-auth-token-value"}\n', encoding="utf-8"
    )
    register_and_index(client, project_id="marked", root=root, languages=["python"])

    for marker in (
        body_marker,
        outside_marker,
        "fixture-secret-token-value",
        "fixture-auth-token-value",
        "outside_secret",
    ):
        search = client.get("/v1/projects/marked/code/search", params={"q": marker})
        assert search.status_code == 200
        assert search.json()["results"] == []
        assert marker not in search.text
        status = client.get("/v1/projects/marked/code/status")
        assert status.status_code == 200
        assert marker not in status.text

    symbol = client.get(
        "/v1/projects/marked/code/symbol",
        params={"qualified_name": "pkg.marked.marked"},
    )
    assert symbol.status_code == 200
    assert body_marker not in symbol.text
    assert outside_marker not in symbol.text


def test_secret_like_content_is_excluded_from_fts_and_redacted_in_explore(
    client: TestClient, tmp_settings: Settings
) -> None:
    root = tmp_settings.database_path.parent / "secretlike"
    write_clean_project(root)
    secret = "sk-abcdefghijklmnopqrstuvwx"
    (root / "pkg" / "leaky.py").write_text(
        "def leaky():\n"
        f'    api_key = "{secret}"\n'
        "    return 1\n"
        "\n"
        "def documented():\n"
        f'    """api_key = "{secret}"""\n'
        "    return 2\n",
        encoding="utf-8",
    )
    register_and_index(client, project_id="secretlike", root=root, languages=["python"])

    for query in ("leaky", "documented", "api_key", "sk-abcdefghijklmnopqrstuvwx"):
        search = client.get("/v1/projects/secretlike/code/search", params={"q": query})
        assert search.status_code == 200
        assert secret not in search.text
        if query in {"documented", "sk-abcdefghijklmnopqrstuvwx"}:
            assert search.json()["results"] == []

    status = client.get("/v1/projects/secretlike/code/status")
    assert status.status_code == 200
    assert secret not in status.text

    explored = client.post("/v1/projects/secretlike/code/explore", json={"query": "leaky"})
    assert explored.status_code == 200
    assert secret not in explored.text
    redacted = [item for item in explored.json()["snippets"] if item["redacted"]]
    assert redacted
    assert all(item["text"] == "[REDACTED]" for item in redacted)
    assert explored.json()["context_limits"]["redacted_snippets"] >= 1


def test_projects_tenants_and_indexed_content_are_isolated(
    client: TestClient, tmp_settings: Settings
) -> None:
    root_python, _ = setup_corpus(client, tmp_settings, "python_project", project_id="proj-a")
    setup_corpus(client, tmp_settings, "typescript_project", project_id="proj-b")
    root_shared_ts = materialize(
        "typescript_project",
        tmp_settings.database_path.parent,
        name="shared-other",
    )
    register_and_index(
        client,
        project_id="shared",
        root=root_python,
        languages=["python"],
    )
    foreign_register = client.put(
        "/v1/projects/shared/code",
        params={"tenant_id": "other"},
        json={"root": str(root_shared_ts), "languages": ["typescript"]},
    )
    assert foreign_register.status_code == 403
    assert foreign_register.json() == {"detail": "tenant not allowed"}
    python_symbol_id = symbol_id_for(client, "proj-a", "app.models.User")

    b_search = client.get("/v1/projects/proj-b/code/search", params={"q": "User", "limit": 50})
    assert b_search.status_code == 200
    assert all(not item["file_path"].startswith("app/") for item in b_search.json()["results"])
    assert {item["file_path"].split("/")[0] for item in b_search.json()["results"]} <= {"src"}

    cross_project_symbol = client.get(
        "/v1/projects/proj-b/code/symbol", params={"symbol_id": python_symbol_id}
    )
    assert cross_project_symbol.status_code == 404
    assert cross_project_symbol.json() == {"detail": "symbol not found"}

    cross_tenant_search = client.get(
        "/v1/projects/proj-a/code/search",
        params={"q": "User", "tenant_id": "other"},
    )
    assert cross_tenant_search.status_code == 403
    assert cross_tenant_search.json() == {"detail": "tenant not allowed"}

    cross_tenant_impact = client.get(
        "/v1/projects/proj-a/code/impact",
        params={"qualified_name": "app.models.User", "tenant_id": "other"},
    )
    assert cross_tenant_impact.status_code == 403
    assert cross_tenant_impact.json() == {"detail": "tenant not allowed"}

    default_shared = client.get(
        "/v1/projects/shared/code/search", params={"q": "User", "limit": 50}
    )
    assert default_shared.status_code == 200
    assert any(
        item["qualified_name"] == "app.models.User" for item in default_shared.json()["results"]
    )
    assert all(
        not item["file_path"].startswith("src/") for item in default_shared.json()["results"]
    )

    other_shared = client.get(
        "/v1/projects/shared/code/search",
        params={"q": "User", "limit": 50, "tenant_id": "other"},
    )
    assert other_shared.status_code == 403
    assert other_shared.json() == {"detail": "tenant not allowed"}
