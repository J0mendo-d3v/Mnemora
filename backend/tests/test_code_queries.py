"""HTTP tests for code query endpoints: search, symbol, graph traversals (S10, S13)."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient

from code_api_support import (
    edge_tuples,
    manifest_edge_tuples,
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


def _get(client: TestClient, project_id: str, endpoint: str, **params: Any) -> Any:
    response = client.get(f"/v1/projects/{project_id}/code/{endpoint}", params=params)
    assert response.status_code == 200, response.text
    body = response.json()
    assert "freshness" in body
    return body


def test_search_filters_pagination_determinism_and_bounds(
    client: TestClient, tmp_settings: Settings
) -> None:
    setup_corpus(client, tmp_settings, "python_project")

    first = _get(client, "python_project", "search", q="User", limit=50)
    second = _get(client, "python_project", "search", q="User", limit=50)
    assert first == second
    assert first["results"]
    assert first["freshness"]["status"] in {"SYNCED", "PENDING", "DEGRADED"}
    assert first["freshness"]["status"] == "DEGRADED"

    all_ids = [item["id"] for item in first["results"]]
    page_one = _get(client, "python_project", "search", q="User", limit=2, offset=0)
    page_two = _get(client, "python_project", "search", q="User", limit=2, offset=2)
    assert [item["id"] for item in page_one["results"]] == all_ids[:2]
    assert [item["id"] for item in page_two["results"]] == all_ids[2:4]
    assert set(page_one["results"][0]) >= {
        "id",
        "kind",
        "name",
        "qualified_name",
        "file_path",
        "language",
        "start_line",
        "end_line",
        "score",
    }

    classes = _get(client, "python_project", "search", q="User", kind="class")
    assert classes["results"]
    assert {item["kind"] for item in classes["results"]} == {"class"}

    services_only = _get(
        client, "python_project", "search", q="User", path_prefix="app/services.py"
    )
    assert services_only["results"]
    assert {item["file_path"] for item in services_only["results"]} == {"app/services.py"}

    wrong_language = _get(client, "python_project", "search", q="User", language="javascript")
    assert wrong_language["results"] == []

    missing = _get(client, "python_project", "search", q="NoSuchSymbolAnywhere")
    assert missing["results"] == []


def test_search_keeps_and_semantics_for_combined_terms(
    client: TestClient, tmp_settings: Settings
) -> None:
    setup_corpus(client, tmp_settings, "python_project")

    single = _get(client, "python_project", "search", q="User", limit=50)
    assert single["results"]
    combined = _get(client, "python_project", "search", q="User MissingSymbolTerm", limit=50)
    assert combined["results"] == []


def test_search_rejects_invalid_input_and_unknown_project(
    client: TestClient, tmp_settings: Settings
) -> None:
    setup_corpus(client, tmp_settings, "python_project")

    blank = client.get("/v1/projects/python_project/code/search", params={"q": "   "})
    assert blank.status_code == 422
    assert blank.json() == {"detail": "query must not be blank"}

    missing_q = client.get("/v1/projects/python_project/code/search")
    assert missing_q.status_code == 422
    assert set(missing_q.json()) == {"detail"}
    assert isinstance(missing_q.json()["detail"], str)

    bad_limit = client.get(
        "/v1/projects/python_project/code/search", params={"q": "User", "limit": 0}
    )
    assert bad_limit.status_code == 422
    assert set(bad_limit.json()) == {"detail"}

    bad_kind = client.get(
        "/v1/projects/python_project/code/search", params={"q": "User", "kind": "bogus"}
    )
    assert bad_kind.status_code == 422
    assert set(bad_kind.json()) == {"detail"}

    unknown = client.get("/v1/projects/missing/code/search", params={"q": "User"})
    assert unknown.status_code == 404
    assert unknown.json() == {"detail": "project not found"}


def test_symbol_lookup_by_id_and_qualified_name(client: TestClient, tmp_settings: Settings) -> None:
    _, manifest = setup_corpus(client, tmp_settings, "python_project")
    expected = next(
        item for item in manifest["symbols"] if item["qualified_name"] == "app.models.User.greet"
    )

    by_name = client.get(
        "/v1/projects/python_project/code/symbol",
        params={"qualified_name": "app.models.User.greet"},
    )
    assert by_name.status_code == 200
    symbol = by_name.json()["symbol"]
    assert symbol["id"]
    assert symbol["kind"] == expected["kind"]
    assert symbol["qualified_name"] == expected["qualified_name"]
    assert symbol["file_path"] == expected["file"]
    assert symbol["start_line"] == expected["start_line"]
    assert symbol["end_line"] >= symbol["start_line"]
    assert "freshness" in by_name.json()

    by_id = client.get(
        "/v1/projects/python_project/code/symbol",
        params={"symbol_id": symbol["id"]},
    )
    assert by_id.status_code == 200
    assert by_id.json()["symbol"]["id"] == symbol["id"]

    unknown = client.get(
        "/v1/projects/python_project/code/symbol",
        params={"qualified_name": "app.missing.nothing"},
    )
    assert unknown.status_code == 404
    assert unknown.json() == {"detail": "symbol not found"}

    neither = client.get("/v1/projects/python_project/code/symbol")
    assert neither.status_code == 422
    assert neither.json() == {"detail": "provide symbol_id or qualified_name"}


@pytest.mark.parametrize("project", ["python_project", "typescript_project"])
def test_callees_callers_and_impact_match_expected_calls_and_references(
    client: TestClient, tmp_settings: Settings, project: str
) -> None:
    _, manifest = setup_corpus(client, tmp_settings, project)

    call_edges = manifest_edge_tuples(manifest, {"CALLS"})
    sources = sorted({item[1] for item in call_edges})
    observed_callees: list[tuple[str, str, str, str]] = []
    for source in sources:
        body = _get(client, project, "callees", qualified_name=source, max_depth=1)
        observed_callees.extend(edge_tuples(body["relations"]))
    assert sorted(observed_callees) == call_edges

    targets = sorted({item[2] for item in call_edges})
    observed_callers: list[tuple[str, str, str, str]] = []
    for target in targets:
        body = _get(client, project, "callers", qualified_name=target, max_depth=1)
        observed_callers.extend(edge_tuples(body["relations"]))
    assert sorted(observed_callers) == call_edges

    impact_edges = manifest_edge_tuples(manifest, {"CALLS", "REFERENCES"})
    impact_targets = sorted({item[2] for item in impact_edges})
    observed_impact: list[tuple[str, str, str, str]] = []
    for target in impact_targets:
        body = _get(client, project, "impact", qualified_name=target, max_depth=1)
        assert body["assumptions"]
        assert any("dynamic dispatch unresolved" in item for item in body["assumptions"])
        observed_impact.extend(edge_tuples(body["relations"]))
    assert sorted(observed_impact) == impact_edges


def test_callers_callees_bounds_truncation_and_transitive_depth(
    client: TestClient, tmp_settings: Settings
) -> None:
    _, manifest = setup_corpus(client, tmp_settings, "python_project")

    transitive = _get(
        client, "python_project", "callees", qualified_name="app.main.main", max_depth=2
    )
    assert edge_tuples(transitive["relations"]) == sorted(
        [
            ("CALLS", "app.main.main", "app.services.build_user", "RESOLVED_EXACT"),
            ("CALLS", "app.services.build_user", "app.models.User", "RESOLVED_EXACT"),
        ]
    )
    assert transitive["truncated"] is False
    assert transitive["bounds"] == {"max_depth": 2, "max_nodes": 200, "max_edges": 500}

    shallow = _get(client, "python_project", "callees", qualified_name="app.main.main", max_depth=1)
    assert edge_tuples(shallow["relations"]) == manifest_edge_tuples(
        manifest, {"CALLS"}, source="app.main.main"
    )
    assert shallow["truncated"] is True
    assert shallow["truncated_depth"] is True

    edge_bounded = _get(
        client,
        "python_project",
        "callees",
        qualified_name="app.main.main",
        max_depth=2,
        max_edges=1,
    )
    assert len(edge_bounded["relations"]) == 1
    assert edge_bounded["truncated"] is True
    assert edge_bounded["truncated_edges"] is True
    assert edge_bounded["returned_edges"] == 1

    node_bounded = _get(
        client,
        "python_project",
        "callers",
        qualified_name="app.services.build_user",
        max_depth=2,
        max_nodes=1,
    )
    assert node_bounded["truncated"] is True
    assert node_bounded["truncated_nodes"] is True
    assert len(node_bounded["nodes"]) == 1
    assert node_bounded["relations"] == []

    impact = _get(client, "python_project", "impact", qualified_name="app.models.User", max_depth=2)
    assert {item["symbol"]["qualified_name"] for item in impact["direct"]} == {
        "app.services.build_user"
    }
    assert {item["symbol"]["qualified_name"] for item in impact["transitive"]} == {
        "app.main.main",
        "scripts.migrate.run_migration",
    }

    for invalid in (
        {"max_depth": 5},
        {"max_depth": -1},
        {"max_nodes": 501},
        {"max_nodes": 0},
        {"max_edges": 1001},
        {"max_edges": 0},
    ):
        response = client.get(
            "/v1/projects/python_project/code/callees",
            params={"qualified_name": "app.main.main", **invalid},
        )
        assert response.status_code == 422, invalid
        assert set(response.json()) == {"detail"}


def test_unresolved_references_stay_separate_from_relations(
    client: TestClient, tmp_settings: Settings
) -> None:
    setup_corpus(client, tmp_settings, "python_project")

    callees = _get(
        client,
        "python_project",
        "callees",
        qualified_name="app.services.UserService.announce",
        max_depth=1,
    )
    assert edge_tuples(callees["relations"]) == [
        (
            "CALLS",
            "app.services.UserService.announce",
            "app.services.UserService.publish",
            "RESOLVED_EXACT",
        )
    ]
    ambiguous = [item for item in callees["unresolved_refs"] if item["name"] == "self.notify"]
    assert len(ambiguous) == 1
    assert ambiguous[0]["confidence"] == "AMBIGUOUS"
    assert ambiguous[0]["reason"] == "multiple_candidates"
    assert ambiguous[0]["candidates"] == [
        "app.services.ConsoleNotifier.notify",
        "app.services.FileNotifier.notify",
    ]
    assert all(
        item["source_qualified_name"] != "self.notify"
        and item["target_qualified_name"] != "self.notify"
        for item in callees["relations"]
    )

    dynamic = _get(client, "python_project", "callees", qualified_name="app.main.main", max_depth=1)
    unresolved = {(item["name"], item["confidence"]) for item in dynamic["unresolved_refs"]}
    assert ("getattr", "UNSUPPORTED_DYNAMIC") in unresolved
    assert ("importlib.import_module", "UNSUPPORTED_DYNAMIC") in unresolved
    assert ("print", "UNRESOLVED") in unresolved

    impact = _get(
        client,
        "python_project",
        "impact",
        qualified_name="app.services.ConsoleNotifier.notify",
        max_depth=1,
    )
    assert any(item["name"] == "self.notify" for item in impact["unresolved_refs"])


def test_dependencies_inheritance_implementations_and_neighborhood(
    client: TestClient, tmp_settings: Settings
) -> None:
    setup_corpus(client, tmp_settings, "python_project")
    setup_corpus(client, tmp_settings, "typescript_project")

    python_deps = _get(
        client, "python_project", "dependencies", qualified_name="app.main", max_depth=2
    )
    assert edge_tuples(python_deps["relations"]) == [
        ("IMPORTS", "app.main", "app.models", "RESOLVED_EXACT"),
        ("IMPORTS", "app.main", "app.services", "RESOLVED_EXACT"),
        ("IMPORTS", "app.services", "app.models", "RESOLVED_EXACT"),
    ]
    assert python_deps["root"]["kind"] == "module"

    ts_deps = _get(
        client, "typescript_project", "dependencies", qualified_name="src/index", max_depth=2
    )
    assert edge_tuples(ts_deps["relations"]) == [
        ("EXPORTS", "src/index", "src/interfaces", "RESOLVED_EXACT"),
        ("EXPORTS", "src/index", "src/models", "RESOLVED_EXACT"),
    ]
    assert all(
        item["target_qualified_name"] != "src/service.buildUser" for item in ts_deps["relations"]
    )

    inheritance = _get(
        client,
        "python_project",
        "inheritance",
        qualified_name="app.base.AuditedRepository",
        direction="outgoing",
        max_depth=2,
    )
    assert edge_tuples(inheritance["relations"]) == [
        ("EXTENDS", "app.base.AuditedRepository", "app.base.BaseRepository", "RESOLVED_EXACT"),
        ("EXTENDS", "app.base.BaseRepository", "app.base.Repository", "RESOLVED_EXACT"),
    ]

    incoming = _get(
        client,
        "python_project",
        "inheritance",
        qualified_name="app.base.Repository",
        direction="incoming",
        max_depth=2,
    )
    assert edge_tuples(incoming["relations"]) == [
        ("EXTENDS", "app.base.AuditedRepository", "app.base.BaseRepository", "RESOLVED_EXACT"),
        ("EXTENDS", "app.base.BaseRepository", "app.base.Repository", "RESOLVED_EXACT"),
    ]

    implementations = _get(
        client,
        "typescript_project",
        "implementations",
        qualified_name="src/interfaces.Repository",
        direction="incoming",
        max_depth=1,
    )
    assert edge_tuples(implementations["relations"]) == [
        ("IMPLEMENTS", "src/service.UserService", "src/interfaces.Repository", "RESOLVED_EXACT")
    ]

    neighborhood = _get(
        client,
        "typescript_project",
        "neighborhood",
        qualified_name="src/service.UserService",
        max_depth=1,
    )
    neighborhood_edges = set(edge_tuples(neighborhood["relations"]))
    assert (
        "EXTENDS",
        "src/service.UserService",
        "src/service.BaseService",
        "RESOLVED_EXACT",
    ) in neighborhood_edges
    assert (
        "IMPLEMENTS",
        "src/service.UserService",
        "src/interfaces.Repository",
        "RESOLVED_EXACT",
    ) in neighborhood_edges

    call_neighborhood = _get(
        client,
        "typescript_project",
        "neighborhood",
        qualified_name="src/service.UserService.save",
        max_depth=1,
    )
    assert (
        "CALLS",
        "src/service.UserService.save",
        "src/service.UserService.record",
        "RESOLVED_EXACT",
    ) in set(edge_tuples(call_neighborhood["relations"]))


def test_query_endpoints_support_symbol_id_and_reject_unknown_symbol(
    client: TestClient, tmp_settings: Settings
) -> None:
    root = tmp_settings.database_path.parent / "clean"
    write_clean_project(root)
    register_and_index(client, project_id="clean", root=root, languages=["python"])
    identifier = symbol_id_for(client, "clean", "pkg.services.build_user")

    callers = _get(client, "clean", "callers", symbol_id=identifier, max_depth=1)
    assert callers["root"]["qualified_name"] == "pkg.services.build_user"
    assert edge_tuples(callers["relations"]) == [
        ("CALLS", "pkg.services.announce", "pkg.services.build_user", "RESOLVED_EXACT"),
    ]
    assert callers["freshness"]["status"] == "SYNCED"
    assert callers["freshness"]["is_current"] is True

    for endpoint in (
        "callers",
        "callees",
        "dependencies",
        "inheritance",
        "implementations",
        "neighborhood",
        "impact",
    ):
        missing = client.get(
            f"/v1/projects/clean/code/{endpoint}",
            params={"qualified_name": "pkg.missing"},
        )
        assert missing.status_code == 404, endpoint
        assert missing.json() == {"detail": "symbol not found"}

        unknown_project = client.get(
            f"/v1/projects/nope/code/{endpoint}",
            params={"qualified_name": "pkg.missing"},
        )
        assert unknown_project.status_code == 404, endpoint
        assert unknown_project.json() == {"detail": "project not found"}


def test_callers_and_impact_report_caller_side_unresolved_method_references(
    client: TestClient, tmp_settings: Settings
) -> None:
    root = tmp_settings.database_path.parent / "spend-unresolved"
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
    register_and_index(client, project_id="spend", root=root, languages=["typescript"])

    for endpoint in ("callers", "impact"):
        body = _get(
            client,
            "spend",
            endpoint,
            qualified_name="src/spend.SpendReporter.report",
            max_depth=1,
        )
        assert body["relations"] == []
        reported = [item for item in body["unresolved_refs"] if item["name"] == "deps.spend.report"]
        assert len(reported) == 1
        assert reported[0]["source_qualified_name"] == "src/spend.Caller.run"
        assert reported[0]["kind"] == "CALLS"
        assert [item["name"] for item in body["unresolved_callers"]] == ["deps.spend.report"]


def test_callers_and_impact_resolve_parameter_field_optional_chaining(
    client: TestClient, tmp_settings: Settings
) -> None:
    root = tmp_settings.database_path.parent / "spend-parameter-field"
    (root / "src").mkdir(parents=True, exist_ok=True)
    (root / "src" / "spend.ts").write_text(
        "export class SpendReporter {\n"
        "  report(): string {\n"
        "    return 'ok';\n"
        "  }\n"
        "}\n"
        "export class OtherReporter {\n"
        "  ghost(): string {\n"
        "    return 'no';\n"
        "  }\n"
        "}\n"
        "export interface SessionIndexDeps {\n"
        "  readonly spend?: SpendReporter | undefined;\n"
        "}\n"
        "export function createSessionIndex(deps: SessionIndexDeps): () => string {\n"
        "  function recordInjection(): string {\n"
        "    return deps.spend?.report() ?? '';\n"
        "  }\n"
        "  return recordInjection;\n"
        "}\n"
        "export function unknownParam(deps: MissingDeps): string {\n"
        "  return deps.spend.report();\n"
        "}\n"
        "export function unknownField(deps: SessionIndexDeps): string {\n"
        "  return deps.unknown.report();\n"
        "}\n"
        "export function unknownMember(deps: SessionIndexDeps): string {\n"
        "  return deps.spend.ghost();\n"
        "}\n",
        encoding="utf-8",
    )
    register_and_index(client, project_id="spend-field", root=root, languages=["typescript"])

    for endpoint in ("callers", "impact"):
        resolved = _get(
            client,
            "spend-field",
            endpoint,
            qualified_name="src/spend.SpendReporter.report",
            max_depth=1,
        )
        assert edge_tuples(resolved["relations"]) == [
            (
                "CALLS",
                "src/spend.createSessionIndex.recordInjection",
                "src/spend.SpendReporter.report",
                "RESOLVED_EXACT",
            )
        ]
        unresolved_callers = {
            item["source_qualified_name"]: item["name"] for item in resolved["unresolved_callers"]
        }
        assert unresolved_callers == {
            "src/spend.unknownParam": "deps.spend.report",
            "src/spend.unknownField": "deps.unknown.report",
        }

    ghost = _get(
        client,
        "spend-field",
        "callers",
        qualified_name="src/spend.OtherReporter.ghost",
        max_depth=1,
    )
    assert ghost["relations"] == []
    assert [item["name"] for item in ghost["unresolved_callers"]] == ["deps.spend.ghost"]


def test_search_finds_nested_function_declaration(
    client: TestClient, tmp_settings: Settings
) -> None:
    root = tmp_settings.database_path.parent / "nested-fn"
    (root / "src").mkdir(parents=True, exist_ok=True)
    (root / "src" / "index.ts").write_text(
        "export function createCodeIndexController(): () => void {\n"
        "  function registerRoot(root: string): void {\n"
        "    void root;\n"
        "  }\n"
        "  return registerRoot;\n"
        "}\n",
        encoding="utf-8",
    )
    register_and_index(client, project_id="nested", root=root, languages=["typescript"])
    results = _get(client, "nested", "search", q="registerRoot")["results"]
    assert "src/index.createCodeIndexController.registerRoot" in {
        item["qualified_name"] for item in results
    }
