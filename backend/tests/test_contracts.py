"""Contract export tests: committed artifacts must match generated contracts."""

from typing import Any

import pytest

from mnemora.contracts.export import (
    CONTRACTS_DIR,
    build_openapi_document,
    find_drift,
    rendered_contracts,
)


def test_committed_contracts_match_generated_artifacts() -> None:
    expected = rendered_contracts()

    assert find_drift(CONTRACTS_DIR) == []

    for relative_path, content in expected.items():
        artifact = CONTRACTS_DIR / relative_path
        assert artifact.is_file(), f"missing contract artifact: {relative_path}"
        assert artifact.read_text(encoding="utf-8") == content


def test_generated_openapi_includes_system_endpoints() -> None:
    document: dict[str, Any] = build_openapi_document()

    paths = document["paths"]
    assert "get" in paths["/health"]
    assert "get" in paths["/diagnostics"]


def test_generated_openapi_includes_memory_endpoints() -> None:
    document: dict[str, Any] = build_openapi_document()

    paths = document["paths"]
    assert "post" in paths["/v1/memory/ingest"]
    assert "get" in paths["/v1/memory/search"]
    assert "get" in paths["/v1/memory/{memory_id}"]


def test_openapi_export_does_not_use_default_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    def fail() -> None:
        raise AssertionError("export must pass temporary settings, not process settings")

    monkeypatch.setattr("mnemora.api.app.get_settings", fail)

    document: dict[str, Any] = build_openapi_document()

    assert "/health" in document["paths"]
