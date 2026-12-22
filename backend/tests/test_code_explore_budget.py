"""Regression test for the binding `code.explore` response byte budget (S11, D10)."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from code_api_support import register_and_index
from mnemora.api import create_app
from mnemora.config.settings import Settings

S11_FIELDS = {
    "query",
    "summary",
    "relevant_symbols",
    "relations",
    "call_paths",
    "dependencies",
    "snippets",
    "impact",
    "unresolved_refs",
    "evidence",
    "freshness",
    "context_limits",
}


def _write_dense_project(
    root: Path, *, file_count: int = 6, functions_per_file: int = 60
) -> list[str]:
    (root / "pkg").mkdir(parents=True, exist_ok=True)
    (root / "pkg" / "__init__.py").write_text("", encoding="utf-8")
    docstring_line = (
        "    " + ("Detailed synthetic documentation line for budget coverage. " * 2).strip()
    )
    paths: list[str] = []
    for file_index in range(file_count):
        functions: list[str] = []
        for function_index in range(functions_per_file):
            calls = " + ".join(
                f"fn_{file_index:02d}_{(function_index + offset) % functions_per_file:02d}(value)"
                for offset in range(1, 4)
            )
            docstring = "\n".join(['    """'] + [docstring_line for _ in range(10)] + ['    """'])
            functions.append(
                f"def fn_{file_index:02d}_{function_index:02d}(value: int) -> int:\n"
                f"{docstring}\n"
                f"    return {calls}\n"
            )
        relative = f"pkg/dense_{file_index:02d}.py"
        (root / relative).write_text("\n".join(functions), encoding="utf-8")
        paths.append(relative)
    return paths


def test_explore_response_budget_holds_when_binding(tmp_path: Path) -> None:
    root = tmp_path / "dense"
    focus_paths = _write_dense_project(root)
    settings = Settings(
        database_path=tmp_path / "budget.db",
        sqlite_busy_timeout_ms=1000,
    )
    app = create_app(settings)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        register_and_index(
            client,
            project_id="pd",
            root=root,
            languages=["python"],
        )

        payload = {
            "query": "NoSuchSymbolAnywhere",
            "focus_paths": focus_paths,
        }

        natural = client.post(
            "/v1/projects/pd/code/explore",
            json={**payload, "max_bytes": 262144},
        )
        assert natural.status_code == 200, natural.text
        assert len(natural.content) > 8192

        for budget in (4096, 8192, 16384):
            response = client.post(
                "/v1/projects/pd/code/explore",
                json={**payload, "max_bytes": budget},
            )
            assert response.status_code == 200, (budget, response.text)
            assert len(response.content) <= budget, (budget, len(response.content))
            body = response.json()
            assert body["context_limits"]["truncated_response_budget"] is True, budget
            assert set(body) >= S11_FIELDS, budget

        first = client.post(
            "/v1/projects/pd/code/explore",
            json={**payload, "max_bytes": 4096},
        )
        second = client.post(
            "/v1/projects/pd/code/explore",
            json={**payload, "max_bytes": 4096},
        )
        assert first.status_code == 200, first.text
        assert second.status_code == 200, second.text
        assert first.content == second.content
