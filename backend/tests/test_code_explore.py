"""HTTP tests for `POST /v1/projects/{project_id}/code/explore` (S11, D10)."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from code_api_support import (
    register_and_index,
    setup_corpus,
    write_clean_project,
)
from mnemora.api import create_app
from mnemora.config.settings import Settings

S11_FIELDS = {
    "summary",
    "relevant_symbols",
    "call_paths",
    "dependencies",
    "snippets",
    "impact",
    "unresolved_refs",
    "freshness",
    "evidence",
    "context_limits",
}


@pytest.fixture
def client(tmp_settings: Settings) -> Iterator[TestClient]:
    app = create_app(tmp_settings)
    with TestClient(app, base_url="http://127.0.0.1") as test_client:
        yield test_client


def _explore_response(client: TestClient, project_id: str, payload: dict[str, Any]) -> Any:
    response = client.post(f"/v1/projects/{project_id}/code/explore", json=payload)
    assert response.status_code == 200, response.text
    return response


def _explore(
    client: TestClient, project_id: str, payload: dict[str, Any], *, tenant_id: str = "default"
) -> dict[str, Any]:
    response = client.post(
        f"/v1/projects/{project_id}/code/explore",
        params={"tenant_id": tenant_id},
        json=payload,
    )
    assert response.status_code == 200, response.text
    return dict(response.json())


def _write_dense_project(root: Path) -> None:
    (root / "pkg").mkdir(parents=True, exist_ok=True)
    (root / "pkg" / "__init__.py").write_text("", encoding="utf-8")
    count = 25
    functions: list[str] = []
    for index in range(count):
        calls = " + ".join(f"fn_{other:02d}(value)" for other in range(count) if other != index)
        functions.append(f"def fn_{index:02d}(value: int) -> int:\n    return {calls} + value\n")
    (root / "pkg" / "dense.py").write_text("\n".join(functions), encoding="utf-8")


@pytest.mark.parametrize(
    ("project", "query", "expected_symbol"),
    [
        ("python_project", "UserService", "app.services.UserService"),
        ("typescript_project", "UserService", "src/service.UserService"),
    ],
)
def test_explore_on_both_corpora_covers_every_s11_field(
    client: TestClient,
    tmp_settings: Settings,
    project: str,
    query: str,
    expected_symbol: str,
) -> None:
    setup_corpus(client, tmp_settings, project)

    body = _explore(client, project, {"query": query})

    assert set(body) >= S11_FIELDS
    assert isinstance(body["summary"], str) and body["summary"]
    assert body["query"] == query
    qualified = {item["qualified_name"] for item in body["relevant_symbols"]}
    assert expected_symbol in qualified
    assert body["relevant_symbols"][0]["qualified_name"] == expected_symbol
    assert body["freshness"]["status"] == "DEGRADED"
    assert body["freshness"]["is_current"] is False
    assert body["freshness"]["parse_errors"] >= 1

    for snippet in body["snippets"]:
        assert {"path", "start_line", "end_line", "text", "stale"} <= set(snippet)
        assert snippet["end_line"] >= snippet["start_line"]
        assert snippet["end_line"] - snippet["start_line"] + 1 <= 40
        assert len(snippet["text"].split("\n")) <= 40
        assert snippet["stale"] is False
    assert len(body["snippets"]) <= 20
    assert body["snippets"]

    assert isinstance(body["call_paths"], list)
    assert isinstance(body["dependencies"], list)
    assert isinstance(body["evidence"], list)
    if body["relations"]:
        assert body["evidence"]
        for item in body["evidence"]:
            assert {
                "relation_kind",
                "source",
                "target",
                "confidence",
                "strategy",
                "evidence_source",
            } <= set(item)
    impact = body["impact"]
    assert {"roots", "direct", "transitive", "relations", "assumptions"} <= set(impact)
    assert impact["assumptions"]
    assert any("dynamic dispatch unresolved" in item for item in impact["assumptions"])
    limits = body["context_limits"]
    assert {
        "max_depth",
        "max_nodes",
        "max_edges",
        "max_snippets",
        "max_snippet_lines",
        "max_chars",
        "returned_nodes",
        "returned_edges",
        "returned_snippets",
        "returned_chars",
        "redacted_snippets",
        "stale_snippets",
        "truncated",
    } <= set(limits)
    assert limits["returned_snippets"] == len(body["snippets"])
    assert limits["returned_chars"] == sum(len(item["text"]) for item in body["snippets"])
    assert limits["returned_chars"] <= limits["max_chars"]


def test_explore_is_deterministic_and_reports_relevant_unresolved_refs(
    client: TestClient, tmp_settings: Settings
) -> None:
    setup_corpus(client, tmp_settings, "python_project")

    first = _explore(client, "python_project", {"query": "notify"})
    second = _explore(client, "python_project", {"query": "notify"})
    assert first == second
    assert any(
        item["name"] == "self.notify" and item["confidence"] == "AMBIGUOUS"
        for item in first["unresolved_refs"]
    )


def test_explore_focus_symbols_paths_and_budget_limits(
    client: TestClient, tmp_settings: Settings
) -> None:
    setup_corpus(client, tmp_settings, "python_project")

    focused = _explore(
        client,
        "python_project",
        {
            "query": "NoSuchSymbolAnywhere",
            "focus_symbols": ["app.services.build_user"],
            "focus_paths": ["app/models.py"],
        },
    )
    qualified = {item["qualified_name"] for item in focused["relevant_symbols"]}
    assert "app.services.build_user" in qualified
    assert "app.models.User" in qualified

    bounded = _explore(
        client,
        "python_project",
        {
            "query": "User",
            "max_snippets": 1,
            "max_snippet_lines": 3,
            "max_chars": 200,
        },
    )
    assert len(bounded["snippets"]) <= 1
    for snippet in bounded["snippets"]:
        assert snippet["end_line"] - snippet["start_line"] + 1 <= 3
    assert bounded["context_limits"]["max_snippets"] == 1
    assert bounded["context_limits"]["max_snippet_lines"] == 3
    assert bounded["context_limits"]["max_chars"] == 200
    assert bounded["context_limits"]["returned_chars"] <= 200
    assert bounded["context_limits"]["truncated_snippets"] is True


def test_explore_rejects_invalid_budget_and_unknown_project(
    client: TestClient, tmp_settings: Settings
) -> None:
    setup_corpus(client, tmp_settings, "python_project")

    invalid_bodies = [
        {"query": "   "},
        {"query": "User", "max_depth": 5},
        {"query": "User", "max_depth": -1},
        {"query": "User", "max_nodes": 501},
        {"query": "User", "max_edges": 1001},
        {"query": "User", "max_snippets": 21},
        {"query": "User", "max_snippet_lines": 41},
        {"query": "User", "max_chars": 10},
        {"query": "User", "max_bytes": 262145},
        {"query": "User", "focus_paths": ["../outside.py"]},
    ]
    for payload in invalid_bodies:
        response = client.post("/v1/projects/python_project/code/explore", json=payload)
        assert response.status_code == 422, payload
        assert set(response.json()) == {"detail"}
        assert isinstance(response.json()["detail"], str)

    missing_query = client.post("/v1/projects/python_project/code/explore", json={})
    assert missing_query.status_code == 422
    assert set(missing_query.json()) == {"detail"}

    unknown = client.post("/v1/projects/missing/code/explore", json={"query": "User"})
    assert unknown.status_code == 404
    assert unknown.json() == {"detail": "project not found"}


def test_explore_marks_stale_snippets_and_degraded_freshness(
    client: TestClient, tmp_settings: Settings
) -> None:
    root = tmp_settings.database_path.parent / "clean"
    write_clean_project(root)
    register_and_index(client, project_id="clean", root=root, languages=["python"])

    fresh = _explore(client, "clean", {"query": "build_user"})
    assert fresh["freshness"]["status"] == "SYNCED"
    assert fresh["freshness"]["is_current"] is True
    assert fresh["context_limits"]["truncated"] is False
    assert fresh["snippets"]
    original = next(
        item for item in fresh["snippets"] if item["qualified_name"] == "pkg.services.build_user"
    )
    assert original["stale"] is False
    assert "return User(name)" in original["text"]

    services = root / "pkg" / "services.py"
    services.write_text(
        services.read_text(encoding="utf-8").replace(
            "return User(name)", "return User(name + '!')"
        ),
        encoding="utf-8",
    )
    stale = _explore(client, "clean", {"query": "build_user"})
    assert stale["freshness"]["status"] == "PENDING"
    assert stale["freshness"]["is_current"] is False
    assert "PENDING" in stale["summary"]
    stale_snippet = next(
        item for item in stale["snippets"] if item["qualified_name"] == "pkg.services.build_user"
    )
    assert stale_snippet["stale"] is True
    assert stale_snippet["text"] == "STALE"
    assert stale["context_limits"]["stale_snippets"] >= 1

    synced = client.post("/v1/projects/clean/code/sync")
    assert synced.status_code == 200, synced.text
    refreshed = _explore(client, "clean", {"query": "build_user"})
    assert refreshed["freshness"]["status"] == "SYNCED"
    assert refreshed["freshness"]["is_current"] is True
    current_snippet = next(
        item
        for item in refreshed["snippets"]
        if item["qualified_name"] == "pkg.services.build_user"
    )
    assert current_snippet["stale"] is False
    assert "return User(name + '!')" in current_snippet["text"]

    main = root / "pkg" / "main.py"
    main.write_text("def broken(:\n    pass\n", encoding="utf-8")
    degraded_sync = client.post("/v1/projects/clean/code/sync")
    assert degraded_sync.status_code == 200, degraded_sync.text
    status = client.get("/v1/projects/clean/code/status")
    assert status.status_code == 200
    assert status.json()["freshness"]["status"] == "DEGRADED"
    assert status.json()["freshness"]["is_current"] is False
    degraded = _explore(client, "clean", {"query": "build_user"})
    assert degraded["freshness"]["status"] == "DEGRADED"
    assert degraded["freshness"]["is_current"] is False
    assert "DEGRADED" in degraded["summary"]


def test_explore_never_returns_whole_files_and_redacts_secrets(
    client: TestClient, tmp_settings: Settings
) -> None:
    root = tmp_settings.database_path.parent / "longfile"
    write_clean_project(root)
    long_body = ["def long_runner():"] + [f"    value_{index} = {index}" for index in range(60)]
    long_body.append("    return value_0")
    (root / "pkg" / "long.py").write_text("\n".join(long_body) + "\n", encoding="utf-8")
    secret = "sk-abcdefghijklmnopqrstuvwx"
    (root / "pkg" / "secretish.py").write_text(
        f'def leaky():\n    api_key = "{secret}"\n    return 1\n',
        encoding="utf-8",
    )
    register_and_index(client, project_id="longfile", root=root, languages=["python"])

    body = _explore(
        client,
        "longfile",
        {"query": "long_runner", "max_snippet_lines": 40, "max_chars": 200},
    )
    assert body["snippets"]
    for snippet in body["snippets"]:
        assert snippet["end_line"] - snippet["start_line"] + 1 <= 40
        assert len(snippet["text"].split("\n")) <= 40
        assert snippet["qualified_name"].split(".")[-1] != "long_pkg"
    assert sum(len(item["text"]) for item in body["snippets"]) <= 200
    assert body["context_limits"]["truncated_chars"] is True or any(
        item["truncated"] for item in body["snippets"]
    )

    leaked = _explore(client, "longfile", {"query": "leaky"})
    assert secret not in leaked["summary"]
    assert secret not in str(leaked)
    redacted = [item for item in leaked["snippets"] if item["redacted"]]
    assert redacted
    assert all(item["text"] == "[REDACTED]" for item in redacted)
    assert leaked["context_limits"]["redacted_snippets"] >= 1


def test_explore_enforces_response_budget_with_deterministic_truncation(
    client: TestClient, tmp_settings: Settings
) -> None:
    root = tmp_settings.database_path.parent / "dense"
    _write_dense_project(root)
    register_and_index(client, project_id="dense", root=root, languages=["python"])

    payload = {
        "query": "NoSuchSymbolAnywhere",
        "focus_paths": ["pkg/dense.py"],
    }
    first_response = _explore_response(client, "dense", payload)
    second_response = _explore_response(client, "dense", payload)
    first = first_response.json()
    second = second_response.json()

    assert first == second
    assert set(first) >= S11_FIELDS
    assert len(first_response.content) <= 65536
    limits = first["context_limits"]
    assert limits["max_bytes"] == 65536
    assert 0 < limits["response_bytes"] <= 65536
    assert limits["truncated"] is True
    assert limits["truncated_response_budget"] is True
    assert len(first["relevant_symbols"]) <= 30
    assert len(first["call_paths"]) <= 60
    assert len(first["dependencies"]) <= 60
    assert len(first["unresolved_refs"]) <= 30
    assert len(first["snippets"]) <= 20
    assert limits["returned_chars"] == sum(len(item["text"]) for item in first["snippets"])
    assert limits["returned_chars"] <= limits["max_chars"]
    assert any(
        limits[name]
        for name in (
            "truncated_relevant_symbols",
            "truncated_relations",
            "truncated_call_paths",
            "truncated_dependencies",
            "truncated_unresolved_refs",
            "truncated_evidence",
            "truncated_impact",
            "truncated_snippets",
            "truncated_chars",
        )
    )

    custom_response = _explore_response(client, "dense", {**payload, "max_bytes": 8192})
    custom = custom_response.json()
    assert len(custom_response.content) <= 8192
    assert custom["context_limits"]["max_bytes"] == 8192
    assert custom["context_limits"]["response_bytes"] <= 8192
    assert custom["context_limits"]["truncated"] is True
    assert set(custom) >= S11_FIELDS
