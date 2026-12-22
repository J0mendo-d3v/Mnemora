"""Regression tests for code query bounds, paths and unresolved caps (S10, S11, S12)."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from code_api_support import register_and_index, setup_corpus, write_clean_project
from mnemora.api import create_app
from mnemora.code_intel.query_ports import MIN_MAX_BYTES
from mnemora.config.settings import Settings


@pytest.fixture
def client(tmp_settings: Settings) -> Iterator[TestClient]:
    app = create_app(tmp_settings)
    with TestClient(app, base_url="http://127.0.0.1") as test_client:
        yield test_client


def _write_dense_project(root: Path, *, count: int = 25) -> None:
    (root / "pkg").mkdir(parents=True, exist_ok=True)
    (root / "pkg" / "__init__.py").write_text("", encoding="utf-8")
    functions: list[str] = []
    for index in range(count):
        calls = " + ".join(f"fn_{other:02d}(value)" for other in range(count) if other != index)
        functions.append(
            f"def fn_{index:02d}(value: int) -> int:\n"
            f"    # dense synthetic symbol {index:02d}\n"
            f"    return {calls} + value\n"
        )
    (root / "pkg" / "dense.py").write_text("\n".join(functions), encoding="utf-8")


def test_explore_rejects_tiny_max_bytes_and_oversized_query_and_focus(
    client: TestClient, tmp_settings: Settings
) -> None:
    setup_corpus(client, tmp_settings, "python_project")

    for payload in (
        {"query": "User", "max_bytes": MIN_MAX_BYTES - 1},
        {"query": "User", "max_bytes": 1},
        {"query": "User", "max_bytes": 4095},
        {"query": "x" * 2001},
        {"query": "User", "focus_symbols": [f"f{index}" for index in range(21)]},
        {"query": "User", "focus_paths": [f"p{index}.py" for index in range(21)]},
        {"query": "User", "focus_symbols": ["x" * 513]},
        {"query": "User", "focus_paths": ["a/" + "x" * 508 + ".py"]},
    ):
        response = client.post("/v1/projects/python_project/code/explore", json=payload)
        assert response.status_code == 422, payload
        assert set(response.json()) == {"detail"}
        assert isinstance(response.json()["detail"], str)

    exact_min = client.post(
        "/v1/projects/python_project/code/explore",
        json={"query": "User", "max_bytes": MIN_MAX_BYTES},
    )
    assert exact_min.status_code == 200, exact_min.text
    assert exact_min.json()["context_limits"]["max_bytes"] == MIN_MAX_BYTES

    long_query = "q" * 1500
    echoed = client.post(
        "/v1/projects/python_project/code/explore",
        json={"query": long_query, "max_bytes": 8192},
    )
    assert echoed.status_code == 200, echoed.text
    body = echoed.json()
    assert body["query"] == "q" * 200
    assert body["context_limits"]["query_truncated"] is True
    assert len(body["query"]) == 200

    accepted_focus = client.post(
        "/v1/projects/python_project/code/explore",
        json={
            "query": "User",
            "focus_symbols": ["app.models.User"] * 20,
            "focus_paths": ["app/models.py"] * 20,
        },
    )
    assert accepted_focus.status_code == 200, accepted_focus.text

    exact_focus_bounds = client.post(
        "/v1/projects/python_project/code/explore",
        json={
            "query": "User",
            "focus_symbols": ["x" * 512],
            "focus_paths": ["a/" + "x" * 507 + ".py"],
        },
    )
    assert exact_focus_bounds.status_code == 200, exact_focus_bounds.text


@pytest.mark.parametrize(
    "target",
    [
        ("python_project", "User"),
        ("typescript_project", "UserService"),
        ("dense", "NoSuchSymbolAnywhere"),
    ],
)
def test_explore_response_budget_is_guaranteed_across_budgets(
    client: TestClient,
    tmp_settings: Settings,
    target: tuple[str, str],
) -> None:
    project, query = target
    if project == "dense":
        root = tmp_settings.database_path.parent / "dense-budget"
        _write_dense_project(root)
        register_and_index(client, project_id="dense", root=root, languages=["python"])
        payload: dict[str, Any] = {"query": query, "focus_paths": ["pkg/dense.py"]}
    else:
        setup_corpus(client, tmp_settings, project)
        payload = {"query": query}

    budgets = [
        4096,
        4097,
        4100,
        4500,
        5000,
        6000,
        8192,
        10000,
        12000,
        16384,
        20000,
        24576,
        32768,
        49152,
        65536,
        98304,
        131072,
        196608,
        262144,
    ]
    budgets.extend(sorted({4096 + ((index * 7919) % (262144 - 4096)) for index in range(1, 13)}))
    for budget in budgets:
        response = client.post(
            f"/v1/projects/{project}/code/explore",
            json={**payload, "max_bytes": budget},
        )
        assert response.status_code == 200, (budget, response.text)
        body = response.json()
        limits = body["context_limits"]
        assert limits["max_bytes"] == budget
        assert 0 < limits["response_bytes"] <= budget, budget
        assert len(response.content) <= budget, (
            budget,
            len(response.content),
            limits["response_bytes"],
        )
        assert body["freshness"]
        assert body["summary"]
        assert "evidence" in body
        if limits["truncated_response_budget"]:
            assert limits["truncated"] is True

    first = client.post(
        f"/v1/projects/{project}/code/explore",
        json={**payload, "max_bytes": 4096},
    )
    second = client.post(
        f"/v1/projects/{project}/code/explore",
        json={**payload, "max_bytes": 4096},
    )
    assert first.json() == second.json()

    long_query = client.post(
        f"/v1/projects/{project}/code/explore",
        json={**payload, "query": "z" * 2000, "max_bytes": 4096},
    )
    assert long_query.status_code == 200, long_query.text
    assert len(long_query.content) <= 4096
    assert long_query.json()["query"] == "z" * 200
    assert long_query.json()["context_limits"]["query_truncated"] is True


def _write_marker_budget_project(root: Path) -> None:
    (root / "pkg").mkdir(parents=True, exist_ok=True)
    (root / "pkg" / "__init__.py").write_text("", encoding="utf-8")
    prefix = 'def first(): return "'
    suffix = '"'
    padding = 196 - len(prefix) - len(suffix)
    (root / "pkg" / "first.py").write_text(
        prefix + ("a" * padding) + suffix + "\n", encoding="utf-8"
    )
    (root / "pkg" / "second.py").write_text(
        'def second():\n    api_key = "sk-abcdefghijklmnopqrstuvwx"\n    return 1\n',
        encoding="utf-8",
    )


def test_explore_snippet_chars_never_exceeded_by_stale_or_redacted_marker(
    client: TestClient, tmp_settings: Settings
) -> None:
    root = tmp_settings.database_path.parent / "marker-budget"
    _write_marker_budget_project(root)
    register_and_index(client, project_id="marker", root=root, languages=["python"])

    redacted_payload = {
        "query": "NoSuchSymbolAnywhere",
        "focus_symbols": ["pkg.first.first", "pkg.second.second"],
        "max_chars": 200,
        "max_bytes": 4096,
    }
    redacted = client.post("/v1/projects/marker/code/explore", json=redacted_payload)
    assert redacted.status_code == 200, redacted.text
    redacted_body = redacted.json()
    limits = redacted_body["context_limits"]
    assert limits["returned_chars"] == 196
    assert limits["returned_chars"] <= 200
    assert sum(len(item["text"]) for item in redacted_body["snippets"]) <= 200
    assert [item["qualified_name"] for item in redacted_body["snippets"]] == ["pkg.first.first"]
    assert limits["truncated_chars"] is True

    second_file = root / "pkg" / "second.py"
    second_file.write_text(
        second_file.read_text(encoding="utf-8").replace("return 1", "return 2"),
        encoding="utf-8",
    )
    stale_payload = {**redacted_payload, "focus_symbols": ["pkg.first.first", "pkg.second.second"]}
    stale = client.post("/v1/projects/marker/code/explore", json=stale_payload)
    assert stale.status_code == 200, stale.text
    stale_body = stale.json()
    stale_limits = stale_body["context_limits"]
    assert stale_limits["returned_chars"] == 196
    assert sum(len(item["text"]) for item in stale_body["snippets"]) <= 200
    assert [item["qualified_name"] for item in stale_body["snippets"]] == ["pkg.first.first"]
    assert stale_limits["truncated_chars"] is True


def _write_many_unresolved_project(root: Path, count: int = 520) -> None:
    (root / "pkg").mkdir(parents=True, exist_ok=True)
    (root / "pkg" / "__init__.py").write_text("", encoding="utf-8")
    calls = "\n".join(f"    external_{index:03d}()" for index in range(count))
    (root / "pkg" / "many.py").write_text(
        f"def caller():\n{calls}\n    return 1\n",
        encoding="utf-8",
    )


def test_unresolved_refs_capped_with_total_and_422_above_hard_max(
    client: TestClient, tmp_settings: Settings
) -> None:
    root = tmp_settings.database_path.parent / "many-unresolved"
    _write_many_unresolved_project(root, 520)
    indexed = register_and_index(client, project_id="many", root=root, languages=["python"])
    assert indexed["counts"]["unresolved"] >= 520

    default = client.get(
        "/v1/projects/many/code/symbol",
        params={"qualified_name": "pkg.many.caller"},
    )
    assert default.status_code == 200, default.text
    default_body = default.json()
    assert len(default_body["unresolved_refs"]) == 100
    assert default_body["unresolved_limit"] == 100
    assert default_body["unresolved_total"] >= 520
    assert default_body["unresolved_truncated"] is True

    capped = client.get(
        "/v1/projects/many/code/symbol",
        params={"qualified_name": "pkg.many.caller", "unresolved_limit": 500},
    )
    assert capped.status_code == 200, capped.text
    capped_body = capped.json()
    assert len(capped_body["unresolved_refs"]) == 500
    assert capped_body["unresolved_limit"] == 500
    assert capped_body["unresolved_total"] >= 520
    assert capped_body["unresolved_truncated"] is True

    for bad_limit in (0, 501, 10000):
        bad = client.get(
            "/v1/projects/many/code/symbol",
            params={"qualified_name": "pkg.many.caller", "unresolved_limit": bad_limit},
        )
        assert bad.status_code == 422, bad_limit
        assert set(bad.json()) == {"detail"}

    graph = client.get(
        "/v1/projects/many/code/callees",
        params={"qualified_name": "pkg.many.caller", "unresolved_limit": 500},
    )
    assert graph.status_code == 200, graph.text
    graph_body = graph.json()
    assert len(graph_body["unresolved_refs"]) == 500
    assert graph_body["unresolved_limit"] == 500
    assert graph_body["unresolved_total"] >= 520
    assert graph_body["unresolved_truncated"] is True

    impact = client.get(
        "/v1/projects/many/code/impact",
        params={"qualified_name": "pkg.many.caller"},
    )
    assert impact.status_code == 200, impact.text
    impact_body = impact.json()
    assert len(impact_body["unresolved_refs"]) == 100
    assert impact_body["unresolved_limit"] == 100
    assert impact_body["unresolved_total"] >= 520
    assert impact_body["unresolved_truncated"] is True

    for bad_limit in (0, 501):
        bad_graph = client.get(
            "/v1/projects/many/code/callees",
            params={"qualified_name": "pkg.many.caller", "unresolved_limit": bad_limit},
        )
        assert bad_graph.status_code == 422, bad_limit

    explored = client.post(
        "/v1/projects/many/code/explore",
        json={"query": "caller", "unresolved_limit": 500, "max_bytes": 262144},
    )
    assert explored.status_code == 200, explored.text
    explored_body = explored.json()
    assert len(explored_body["unresolved_refs"]) == 500
    limits = explored_body["context_limits"]
    assert limits["unresolved_limit"] == 500
    assert limits["unresolved_effective_limit"] == 500
    assert limits["unresolved_budget_shrunk"] is False
    assert limits["unresolved_total"] >= 520
    assert limits["unresolved_truncated"] is True

    bad_explore = client.post(
        "/v1/projects/many/code/explore",
        json={"query": "caller", "unresolved_limit": 501},
    )
    assert bad_explore.status_code == 422
    assert set(bad_explore.json()) == {"detail"}


def test_dot_segments_rejected_in_focus_paths_and_search_path_prefix(
    client: TestClient, tmp_settings: Settings
) -> None:
    setup_corpus(client, tmp_settings, "python_project")

    for path in ("./app/models.py", "app/./models.py", "."):
        explore = client.post(
            "/v1/projects/python_project/code/explore",
            json={"query": "User", "focus_paths": [path]},
        )
        assert explore.status_code == 422, (path, explore.text)
        assert "invalid focus path:" in explore.json()["detail"]

        search = client.get(
            "/v1/projects/python_project/code/search",
            params={"q": "User", "path_prefix": path},
        )
        assert search.status_code == 422, (path, search.text)
        assert "invalid path_prefix:" in search.json()["detail"]

    direct = client.get(
        "/v1/projects/python_project/code/search",
        params={"q": "User", "path_prefix": "app/./models.py"},
    )
    assert direct.status_code == 422
    assert set(direct.json()) == {"detail"}


def test_behavior_change_422_messages_are_exact(client: TestClient, tmp_settings: Settings) -> None:
    setup_corpus(client, tmp_settings, "python_project")

    tiny_budget = client.post(
        "/v1/projects/python_project/code/explore",
        json={"query": "User", "max_bytes": 4095},
    )
    assert tiny_budget.status_code == 422
    assert tiny_budget.json() == {
        "detail": "body.max_bytes: Input should be greater than or equal to 4096"
    }

    focus_dot = client.post(
        "/v1/projects/python_project/code/explore",
        json={"query": "User", "focus_paths": ["./app/models.py"]},
    )
    assert focus_dot.status_code == 422
    assert focus_dot.json() == {
        "detail": (
            "invalid focus path: relative path contains an invalid segment: './app/models.py'"
        )
    }

    search_dot = client.get(
        "/v1/projects/python_project/code/search",
        params={"q": "User", "path_prefix": "a/./b"},
    )
    assert search_dot.status_code == 422
    assert search_dot.json() == {
        "detail": "invalid path_prefix: relative path contains an invalid segment: 'a/./b'"
    }


def test_validate_relative_path_keeps_backslash_and_rejects_dot_segments() -> None:
    from mnemora.code_intel.paths import validate_relative_path

    assert validate_relative_path("weird\\x2ddir/inner.py") == "weird\\x2ddir/inner.py"
    for bad in (".", "./a.py", "a/./b.py", "a//b.py", "/abs.py", "a/../b.py"):
        with pytest.raises(ValueError):
            validate_relative_path(bad)


def test_freshness_cache_setting_exposes_cached_flag_and_put_invalidates(
    tmp_path: Path,
) -> None:
    settings = Settings(
        database_path=tmp_path / "cache.db",
        sqlite_busy_timeout_ms=1000,
        code_freshness_cache_ms=5000,
    )
    app = create_app(settings)
    with TestClient(app, base_url="http://127.0.0.1") as cached_client:
        root = tmp_path / "clean-cache"
        write_clean_project(root)
        registered = register_and_index(
            cached_client, project_id="clean-cache", root=root, languages=["python"]
        )
        assert registered["freshness"]["cached"] is False
        assert registered["freshness"]["age_ms"] == 0

        first_status = cached_client.get("/v1/projects/clean-cache/code/status")
        assert first_status.status_code == 200, first_status.text
        assert first_status.json()["freshness"]["cached"] is True
        assert first_status.json()["freshness"]["age_ms"] >= 0

        updated = cached_client.put(
            "/v1/projects/clean-cache/code",
            json={
                "root": str(root),
                "languages": ["python"],
                "extra_ignores": ["generated/**"],
            },
        )
        assert updated.status_code == 200, updated.text
        assert updated.json()["freshness"]["cached"] is False
        assert updated.json()["freshness"]["age_ms"] == 0

    default_settings = Settings(
        database_path=tmp_path / "default-cache.db",
        sqlite_busy_timeout_ms=1000,
    )
    assert default_settings.code_freshness_cache_ms == 0
    default_app = create_app(default_settings)
    with TestClient(default_app, base_url="http://127.0.0.1") as default_client:
        default_root = tmp_path / "clean-default"
        write_clean_project(default_root)
        register_and_index(
            default_client,
            project_id="clean-default",
            root=default_root,
            languages=["python"],
        )
        status_one = default_client.get("/v1/projects/clean-default/code/status")
        status_two = default_client.get("/v1/projects/clean-default/code/status")
        assert status_one.json()["freshness"]["cached"] is False
        assert status_two.json()["freshness"]["cached"] is False
        assert status_two.json()["freshness"]["age_ms"] == 0
