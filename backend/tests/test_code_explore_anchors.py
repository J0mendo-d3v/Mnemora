"""Tests for exact-name anchoring and anchor call paths in `code.explore` (S4, S10)."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from code_api_support import register_and_index
from mnemora.api import create_app
from mnemora.code_intel.query_ports import QuerySearchHit
from mnemora.config.settings import Settings
from mnemora.infra.sqlite.code_queries import SqliteCodeQueryReadPort

# The documented deterministic wholesale block drop order of the explore budget.
EXPECTED_DROP_ORDER = (
    "evidence",
    "call_paths",
    "dependencies",
    "snippets",
    "impact",
    "unresolved_refs",
    "relations",
    "relevant_symbols",
    "anchors",
    "anchor_call_paths",
    "unresolved_callers",
)


@pytest.fixture
def client(tmp_settings: Settings) -> Iterator[TestClient]:
    app = create_app(tmp_settings)
    with TestClient(app, base_url="http://127.0.0.1") as test_client:
        yield test_client


def _explore(
    client: TestClient,
    project_id: str,
    payload: dict[str, Any],
) -> dict[str, Any]:
    response = client.post(f"/v1/projects/{project_id}/code/explore", json=payload)
    assert response.status_code == 200, response.text
    return dict(response.json())


def _write_flow_project(root: Path) -> None:
    (root / "pkg").mkdir(parents=True, exist_ok=True)
    (root / "pkg" / "__init__.py").write_text("", encoding="utf-8")
    (root / "pkg" / "flow.py").write_text(
        "DEFAULT_LIMIT = 25\n"
        "\n"
        "def build_user(name: str) -> str:\n"
        "    return name\n"
        "\n"
        "def place_order(name: str) -> str:\n"
        "    return build_user(name)\n"
        "\n"
        "def uses_limit() -> int:\n"
        "    return DEFAULT_LIMIT\n"
        "\n"
        "def orphan_one() -> int:\n"
        "    return 1\n"
        "\n"
        "def orphan_two() -> int:\n"
        "    return 2\n",
        encoding="utf-8",
    )


def _write_names_project(root: Path) -> None:
    (root / "pkg").mkdir(parents=True, exist_ok=True)
    (root / "pkg" / "__init__.py").write_text("", encoding="utf-8")
    (root / "pkg" / "names.py").write_text(
        "def build_user(name: str) -> str:\n"
        "    return name\n"
        "\n"
        "def formatReport(name: str) -> str:\n"
        "    return name\n"
        "\n"
        "def recordSpend(name: str) -> str:\n"
        "    return name\n",
        encoding="utf-8",
    )


def _write_unresolved_project(root: Path) -> None:
    (root / "src").mkdir(parents=True, exist_ok=True)
    (root / "src" / "spend.ts").write_text(
        "export class SpendReporter {\n"
        "  report(): string {\n"
        "    return 'ok';\n"
        "  }\n"
        "}\n"
        "\n"
        "export class Caller {\n"
        "  run(deps: { spend: { report(): string } }): string {\n"
        "    return deps.spend.report();\n"
        "  }\n"
        "}\n",
        encoding="utf-8",
    )


def _write_hub_anchor_project(root: Path) -> str:
    (root / "pkg").mkdir(parents=True, exist_ok=True)
    (root / "pkg" / "__init__.py").write_text("", encoding="utf-8")
    (root / "pkg" / "hub.py").write_text(
        "def leaf_step(value: int) -> int:\n"
        "    return value\n"
        "\n"
        "def middle_step(value: int) -> int:\n"
        "    return leaf_step(value)\n"
        "\n"
        "def hub_entry(value: int) -> int:\n"
        "    return middle_step(value)\n",
        encoding="utf-8",
    )
    for index in range(20):
        (root / "pkg" / f"caller_{index:02d}.py").write_text(
            f"def caller_{index:02d}(value: int) -> int:\n    return hub_entry(value)\n",
            encoding="utf-8",
        )
    return "`hub_entry` `middle_step` `leaf_step`"


def _write_dense_anchor_project(root: Path) -> list[str]:
    (root / "pkg").mkdir(parents=True, exist_ok=True)
    (root / "pkg" / "__init__.py").write_text("", encoding="utf-8")
    names = [f"anchor_{index:02d}" for index in range(6)]
    functions: list[str] = []
    for index, name in enumerate(names):
        calls = " + ".join(
            f"{other}(value)"
            for other_index, other in enumerate(names)
            if other_index != index and other_index <= index + 2
        )
        body = f"    return {calls} + value" if calls else "    return value"
        functions.append(
            f"def {name}(value: int) -> int:\n    # dense anchor snippet {index}\n{body}\n"
        )
    (root / "pkg" / "dense.py").write_text("\n".join(functions), encoding="utf-8")
    for index in range(8):
        (root / "pkg" / f"extra_{index}.py").write_text(
            f"def helper_{index:02d}(value: int) -> int:\n    return value\n",
            encoding="utf-8",
        )
    return names


def test_explore_returns_definitive_call_and_reference_paths_between_anchors(
    client: TestClient, tmp_settings: Settings
) -> None:
    root = tmp_settings.database_path.parent / "anchor-flow"
    _write_flow_project(root)
    register_and_index(client, project_id="anchor-flow", root=root, languages=["python"])

    calls_body = _explore(
        client,
        "anchor-flow",
        {"query": "`place_order` and `build_user`"},
    )
    assert [item["qualified_name"] for item in calls_body["anchors"]] == [
        "pkg.flow.place_order",
        "pkg.flow.build_user",
    ]
    assert calls_body["anchor_path_status"] == "found"
    paths = calls_body["anchor_call_paths"]
    assert paths
    first = paths[0]
    assert first["nodes"] == ["pkg.flow.place_order", "pkg.flow.build_user"]
    assert [edge["edge_kind"] for edge in first["edges"]] == ["CALLS"]
    assert all(
        edge["confidence"] in {"RESOLVED_EXACT", "RESOLVED_STATIC"} for edge in first["edges"]
    )
    keys = list(calls_body)
    assert keys.index("anchors") < keys.index("snippets")
    assert keys.index("anchor_call_paths") < keys.index("snippets")

    refs_body = _explore(
        client,
        "anchor-flow",
        {"query": "`uses_limit` and `DEFAULT_LIMIT`"},
    )
    assert refs_body["anchor_path_status"] == "found"
    refs_paths = refs_body["anchor_call_paths"]
    assert refs_paths
    assert [edge["edge_kind"] for edge in refs_paths[0]["edges"]] == ["REFERENCES"]


def test_exact_name_anchors_are_not_displaced_by_higher_scoring_fts(
    client: TestClient,
    tmp_settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root = tmp_settings.database_path.parent / "anchor-priority"
    (root / "pkg").mkdir(parents=True, exist_ok=True)
    (root / "pkg" / "__init__.py").write_text("", encoding="utf-8")
    (root / "pkg" / "target.py").write_text(
        "def rare_symbol() -> int:\n    return 1\n",
        encoding="utf-8",
    )
    (root / "pkg" / "noise.py").write_text(
        "def noise_helper() -> int:\n    return 2\n",
        encoding="utf-8",
    )
    register_and_index(client, project_id="anchor-priority", root=root, languages=["python"])

    original = SqliteCodeQueryReadPort.search_symbols

    def boosted(
        self: SqliteCodeQueryReadPort,
        query: str,
        **kwargs: Any,
    ) -> tuple[QuerySearchHit, ...]:
        hits = list(original(self, query, **kwargs))
        noise = self.find_symbols_by_name(
            "noise_helper",
            tenant_id=kwargs["tenant_id"],
            project_id=kwargs["project_id"],
        )
        if noise:
            hits.insert(0, QuerySearchHit(symbol=noise[0], score=10_000_000.0))
        return tuple(hits)

    monkeypatch.setattr(SqliteCodeQueryReadPort, "search_symbols", boosted)

    body = _explore(client, "anchor-priority", {"query": "`rare_symbol`"})
    assert body["anchors"][0]["qualified_name"] == "pkg.target.rare_symbol"
    assert body["relevant_symbols"][0]["qualified_name"] == "pkg.target.rare_symbol"
    qualified = [item["qualified_name"] for item in body["relevant_symbols"]]
    if "pkg.noise.noise_helper" in qualified:
        assert qualified.index("pkg.target.rare_symbol") < qualified.index("pkg.noise.noise_helper")


def test_camel_case_and_snake_case_names_both_anchor(
    client: TestClient, tmp_settings: Settings
) -> None:
    root = tmp_settings.database_path.parent / "anchor-styles"
    _write_names_project(root)
    register_and_index(client, project_id="anchor-styles", root=root, languages=["python"])

    body = _explore(client, "anchor-styles", {"query": "build_user formatReport"})
    assert [item["qualified_name"] for item in body["anchors"]] == [
        "pkg.names.build_user",
        "pkg.names.formatReport",
    ]

    snake_variant = _explore(client, "anchor-styles", {"query": "record_spend"})
    assert [item["qualified_name"] for item in snake_variant["anchors"]] == [
        "pkg.names.recordSpend"
    ]


def test_module_qualified_dotted_names_anchor(client: TestClient, tmp_settings: Settings) -> None:
    root = tmp_settings.database_path.parent / "anchor-module-qualified"
    _write_unresolved_project(root)
    register_and_index(
        client, project_id="anchor-module-qualified", root=root, languages=["typescript"]
    )

    class_body = _explore(client, "anchor-module-qualified", {"query": "spend.SpendReporter"})
    assert [item["qualified_name"] for item in class_body["anchors"]] == ["src/spend.SpendReporter"]

    method_body = _explore(
        client,
        "anchor-module-qualified",
        {"query": "spend.SpendReporter.report"},
    )
    assert [item["qualified_name"] for item in method_body["anchors"]] == [
        "src/spend.SpendReporter.report"
    ]

    mid_token = _explore(client, "anchor-module-qualified", {"query": "pend.SpendReporter"})
    assert all(
        item["qualified_name"] != "src/spend.SpendReporter" for item in mid_token.get("anchors", [])
    )


def test_anchor_status_never_found_without_anchor_payload(
    client: TestClient, tmp_settings: Settings
) -> None:
    root = tmp_settings.database_path.parent / "anchor-hub"
    query = _write_hub_anchor_project(root)
    register_and_index(client, project_id="anchor-hub", root=root, languages=["python"])

    observed_dropped = False
    for budget in (4096, 8192, 16384, 65536, 262144):
        response = client.post(
            "/v1/projects/anchor-hub/code/explore",
            json={"query": query, "max_bytes": budget},
        )
        assert response.status_code == 200, (budget, response.text)
        assert len(response.content) <= budget, (budget, len(response.content))
        body = response.json()
        status = body.get("anchor_path_status")
        dropped = body["context_limits"]["dropped_blocks"]
        if status == "found":
            assert body.get("anchor_call_paths")
            assert body.get("anchors")
        if "anchors" in dropped:
            observed_dropped = True
            assert "anchors" not in body
            assert status != "found"
        if "anchor_call_paths" in dropped:
            observed_dropped = True
            assert "anchor_call_paths" not in body
            assert status not in ("found", "no_definitive_path")
        if status == "truncated":
            assert "anchors" in dropped or "anchor_call_paths" in dropped
            assert body["context_limits"]["truncated"] is True
        if status in ("found", "no_definitive_path"):
            assert "anchors" not in dropped
            assert "anchor_call_paths" not in dropped
        assert body.get("anchors") != []
        assert body.get("anchor_call_paths") != []
    assert observed_dropped


def test_explore_extracts_backticks_dotted_and_file_path_names(
    client: TestClient, tmp_settings: Settings
) -> None:
    root = tmp_settings.database_path.parent / "anchor-shapes"
    _write_flow_project(root)
    register_and_index(client, project_id="anchor-shapes", root=root, languages=["python"])

    dotted = _explore(client, "anchor-shapes", {"query": "`pkg.flow.place_order`"})
    assert [item["qualified_name"] for item in dotted["anchors"]] == ["pkg.flow.place_order"]

    path_body = _explore(client, "anchor-shapes", {"query": "pkg/flow.py"})
    path_anchors = {item["qualified_name"] for item in path_body["anchors"]}
    assert {
        "pkg.flow.build_user",
        "pkg.flow.place_order",
        "pkg.flow.uses_limit",
    } <= path_anchors
    assert len(path_body["anchors"]) <= 6


def test_explore_reports_no_definitive_path_with_unresolved_callers(
    client: TestClient, tmp_settings: Settings
) -> None:
    root = tmp_settings.database_path.parent / "anchor-no-path"
    _write_unresolved_project(root)
    register_and_index(client, project_id="anchor-no-path", root=root, languages=["typescript"])

    body = _explore(
        client,
        "anchor-no-path",
        {"query": "`SpendReporter.report`"},
    )
    assert [item["qualified_name"] for item in body["anchors"]] == [
        "src/spend.SpendReporter.report"
    ]
    assert body["anchor_call_paths"] == []
    assert body["anchor_path_status"] == "no_definitive_path"
    assert [item["name"] for item in body["unresolved_callers"]] == ["deps.spend.report"]
    keys = list(body)
    assert keys.index("unresolved_callers") < keys.index("snippets")
    assert all(
        not (
            edge["source_qualified_name"] == "src/spend.Caller.run"
            and edge["target_qualified_name"] == "src/spend.SpendReporter.report"
        )
        for edge in body["relations"]
    )


def test_extract_query_names_bounds_styles_and_lengths() -> None:
    from mnemora.code_intel.explore_anchors import (
        MAX_ANCHOR_NAME_CHARS,
        MAX_ANCHOR_NAMES,
        extract_query_names,
    )

    names = extract_query_names(
        "trace `SpendReporter.report` with build_user, formatReport, "
        "DEFAULT_LIMIT, src/spend.ts and plain words"
    )
    assert "SpendReporter.report" in names
    assert "build_user" in names
    assert "formatReport" in names
    assert "DEFAULT_LIMIT" in names
    assert "src/spend.ts" in names
    assert "plain" not in names

    many = " ".join(f"fn_{index}" for index in range(20))
    assert len(extract_query_names(many)) == MAX_ANCHOR_NAMES

    overlong = "a" * (MAX_ANCHOR_NAME_CHARS + 1)
    assert extract_query_names(overlong) == ()
    assert extract_query_names(f"`{overlong}`") == ()


def test_anchor_blocks_keep_the_explore_byte_budget_and_documented_shrink_order(
    client: TestClient, tmp_settings: Settings
) -> None:
    root = tmp_settings.database_path.parent / "anchor-budget"
    names = _write_dense_anchor_project(root)
    register_and_index(client, project_id="anchor-budget", root=root, languages=["python"])
    query = " ".join(f"`{name}`" for name in names)

    for budget in (4096, 8192, 65536):
        response = client.post(
            "/v1/projects/anchor-budget/code/explore",
            json={"query": query, "max_bytes": budget},
        )
        assert response.status_code == 200, (budget, response.text)
        assert len(response.content) <= budget, (budget, len(response.content))
        body = response.json()
        limits = body["context_limits"]
        assert limits["response_bytes"] <= budget
        assert {
            "truncated_anchors",
            "truncated_anchor_call_paths",
            "truncated_unresolved_callers",
        } <= set(limits)
        dropped = limits["dropped_blocks"]
        expected_order = [name for name in EXPECTED_DROP_ORDER if name in dropped]
        assert dropped == expected_order, (budget, dropped)
        if limits["truncated_response_budget"]:
            assert limits["truncated"] is True

    first = client.post(
        "/v1/projects/anchor-budget/code/explore",
        json={"query": query, "max_bytes": 4096},
    )
    second = client.post(
        "/v1/projects/anchor-budget/code/explore",
        json={"query": query, "max_bytes": 4096},
    )
    assert first.status_code == 200, first.text
    assert second.status_code == 200, second.text
    assert first.content == second.content
    body = first.json()
    if "anchors" in body:
        assert len(body["anchors"]) <= 6
    else:
        assert body["context_limits"]["truncated_anchors"] is True
    if "anchor_call_paths" in body:
        assert len(body["anchor_call_paths"]) <= 20
