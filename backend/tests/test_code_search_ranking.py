"""Behavior tests for identifier-segment search ranking (S3, S10, C2)."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from code_api_support import register_and_index
from mnemora.api import create_app
from mnemora.code_intel.query_ports import CodeQueryValidationError
from mnemora.code_intel.search_ranking import (
    MAX_SEARCH_CANDIDATES,
    MAX_SEARCH_QUERY_CHARS,
)
from mnemora.config.settings import Settings


@pytest.fixture
def client(tmp_settings: Settings) -> Iterator[TestClient]:
    app = create_app(tmp_settings)
    with TestClient(app, base_url="http://127.0.0.1") as test_client:
        yield test_client


def _write(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def _search(
    client: TestClient, project: str, query: str, **params: object
) -> list[dict[str, object]]:
    response = client.get(
        f"/v1/projects/{project}/code/search",
        params={"q": query, **params},
    )
    assert response.status_code == 200, response.text
    return list(response.json()["results"])


def _write_spend_project(root: Path) -> None:
    _write(
        root / "src" / "spend.ts",
        "export class SpendReporter {\n  report(): void {}\n}\n\n"
        "export class SpendReporterExtra {\n  report(): void {}\n}\n\n"
        "export class ReporterSpend {\n  run(): void {}\n}\n",
    )
    _write(
        root / "src" / "registry.ts",
        "export function registerRoot(): void {}\n\nexport function deregisterRoot(): void {}\n",
    )


def test_spend_reporter_multi_word_query_ranks_the_compound_symbol_first(
    client: TestClient, tmp_settings: Settings
) -> None:
    root = tmp_settings.database_path.parent / "segment-ranking"
    _write_spend_project(root)
    register_and_index(client, project_id="segments", root=root, languages=["typescript"])

    for query in ("spend reporter", "SpendReporter", "spend_reporter", "spendReporter"):
        results = _search(client, "segments", query)
        assert results, query
        assert results[0]["qualified_name"] == "src/spend.SpendReporter", query

    # The exact segment-sequence match ranks ahead of the longer prefix match,
    # which itself ranks ahead of the reordered BM25-only match.
    multi = [item["qualified_name"] for item in _search(client, "segments", "spend reporter")]
    assert multi.index("src/spend.SpendReporter") < multi.index("src/spend.SpendReporterExtra")
    assert multi.index("src/spend.SpendReporterExtra") < multi.index("src/spend.ReporterSpend")


def test_register_root_case_and_separator_variants_find_the_same_symbol(
    client: TestClient, tmp_settings: Settings
) -> None:
    root = tmp_settings.database_path.parent / "segment-variants"
    _write_spend_project(root)
    register_and_index(client, project_id="variants", root=root, languages=["typescript"])

    seen: list[list[str]] = []
    for query in ("registerRoot", "register_root", "register root"):
        results = _search(client, "variants", query)
        assert results, query
        assert results[0]["qualified_name"] == "src/registry.registerRoot", query
        seen.append([str(item["qualified_name"]) for item in results])
    assert seen[0] == seen[1] == seen[2]
    assert seen[0][0] == "src/registry.registerRoot"


def test_prefix_match_ranks_before_bm25_and_ties_break_by_qualified_name(
    client: TestClient, tmp_settings: Settings
) -> None:
    root = tmp_settings.database_path.parent / "segment-prefix-ties"
    _write(
        root / "pkg" / "b.py",
        "def widget():\n    return 1\n\ndef build_widget():\n    return 2\n",
    )
    _write(
        root / "pkg" / "a.py",
        "def widget():\n    return 1\n\ndef widget_builder():\n    return 2\n",
    )
    _write(
        root / "pkg" / "z.py",
        "def other_widget():\n    return 3\n",
    )
    register_and_index(client, project_id="prefix-ties", root=root, languages=["python"])

    results = _search(client, "prefix-ties", "widget")
    names = [str(item["qualified_name"]) for item in results]
    assert names[:2] == ["pkg.a.widget", "pkg.b.widget"]
    assert names.index("pkg.a.widget_builder") < names.index("pkg.z.other_widget")
    assert names.index("pkg.a.widget") < names.index("pkg.a.widget_builder")
    repeat = _search(client, "prefix-ties", "widget")
    assert names == [str(item["qualified_name"]) for item in repeat]


def test_test_fixture_and_generated_paths_are_lower_weighted_never_hidden(
    client: TestClient, tmp_settings: Settings
) -> None:
    root = tmp_settings.database_path.parent / "segment-path-weight"
    for relative in (
        "app/widget.py",
        "tests/widget.py",
        "fixtures/widget.py",
        "generated/widget.py",
    ):
        _write(root / relative, "def build_widget():\n    return 1\n")
    register_and_index(client, project_id="path-weight", root=root, languages=["python"])

    results = _search(client, "path-weight", "build widget")
    by_path = {str(item["file_path"]): item for item in results}
    assert set(by_path) == {
        "app/widget.py",
        "tests/widget.py",
        "fixtures/widget.py",
        "generated/widget.py",
    }
    ordered_paths = [str(item["file_path"]) for item in results]
    assert ordered_paths[0] == "app/widget.py"
    normal_score = float(by_path["app/widget.py"]["score"])  # type: ignore[arg-type]
    assert all(
        normal_score > float(by_path[path]["score"])  # type: ignore[arg-type]
        for path in ("tests/widget.py", "fixtures/widget.py", "generated/widget.py")
    )


def test_multi_token_query_matches_leading_segments_exactly_not_incidental_module_tokens(
    client: TestClient, tmp_settings: Settings
) -> None:
    root = tmp_settings.database_path.parent / "segment-leading-exact"
    _write(root / "tests" / "__init__.py", "")
    _write(
        root / "tests" / "test_orders.py",
        "def test_place_order():\n    return 1\n",
    )
    register_and_index(client, project_id="leading-exact", root=root, languages=["python"])

    results = _search(client, "leading-exact", "order test")
    assert results[0]["qualified_name"] == "tests.test_orders.test_place_order"


def test_single_segment_prefix_does_not_outrank_a_signature_match(
    client: TestClient, tmp_settings: Settings
) -> None:
    root = tmp_settings.database_path.parent / "segment-const"
    _write(
        root / "src" / "models.ts",
        "export const DEFAULT_LIMIT = 25;\n\n"
        "export class Customer {\n  constructor(public name: string) {}\n}\n",
    )
    register_and_index(client, project_id="const", root=root, languages=["typescript"])

    results = _search(client, "const", "const")
    assert results[0]["qualified_name"] == "src/models.DEFAULT_LIMIT"


def test_exact_name_definition_ranks_above_module_symbol_with_the_same_name(
    client: TestClient, tmp_settings: Settings
) -> None:
    root = tmp_settings.database_path.parent / "segment-module-kind"
    _write(root / "pkg" / "orders.py", "def helper():\n    return 1\n")
    _write(root / "pkg" / "defs.py", "def orders():\n    return 2\n")
    register_and_index(client, project_id="module-kind", root=root, languages=["python"])

    results = _search(client, "module-kind", "orders")
    names = [str(item["qualified_name"]) for item in results]
    assert "pkg.orders" in names
    assert names.index("pkg.defs.orders") < names.index("pkg.orders")


def test_search_bounds_query_length_segments_and_candidates(
    client: TestClient, tmp_settings: Settings
) -> None:
    root = tmp_settings.database_path.parent / "segment-bounds"
    declarations = "\n".join(
        f"def bulk_symbol_{index:04d}():\n    return {index}\n"
        for index in range(MAX_SEARCH_CANDIDATES + 25)
    )
    _write(root / "pkg" / "many.py", declarations)
    _write(root / "pkg" / "target.py", "def LongSegmentedName():\n    return 1\n")
    register_and_index(client, project_id="bounds", root=root, languages=["python"])

    too_long = client.get(
        "/v1/projects/bounds/code/search",
        params={"q": "x" * (MAX_SEARCH_QUERY_CHARS + 1)},
    )
    assert too_long.status_code == 422
    assert set(too_long.json()) == {"detail"}

    long_name = "_".join(f"seg{index:02d}" for index in range(40))
    results = _search(client, "bounds", long_name)
    assert len(results) <= 20

    bounded = _search(client, "bounds", "bulk symbol", limit=20)
    assert len(bounded) == 20
    assert bounded == _search(client, "bounds", "bulk symbol", limit=20)
    assert all(str(item["qualified_name"]).startswith("pkg.many.bulk_symbol_") for item in bounded)

    from mnemora.infra.sqlite.code_queries import SqliteCodeQueryReadPort
    from mnemora.infra.sqlite.connection import connect

    connection = connect(tmp_settings.database_path, busy_timeout_ms=1000)
    try:
        raw_hits = SqliteCodeQueryReadPort(connection).search_symbols(
            "bulk symbol",
            tenant_id="default",
            project_id="bounds",
            limit=MAX_SEARCH_CANDIDATES + 50,
        )
        assert len(raw_hits) == MAX_SEARCH_CANDIDATES
    finally:
        connection.close()

    from mnemora.code_intel.queries import CodeQueryService
    from mnemora.code_intel.registration import RegisteredProject

    class _UnusedReadPort:
        def search_symbols(self, *_args: object, **_kwargs: object) -> object:
            raise AssertionError("search must reject an oversized query before reading")

    service = CodeQueryService(
        read_port=_UnusedReadPort(),  # type: ignore[arg-type]
        freshness=None,  # type: ignore[arg-type]
    )
    project = RegisteredProject(
        tenant_id="default",
        project_id="bounds",
        canonical_root=str(root),
        languages=(),
        extra_ignores=(),
    )
    with pytest.raises(
        CodeQueryValidationError,
        match=f"query must be at most {MAX_SEARCH_QUERY_CHARS} characters",
    ):
        service.search(project, query="x" * (MAX_SEARCH_QUERY_CHARS + 1))
