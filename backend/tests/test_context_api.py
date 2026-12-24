"""HTTP tests for the provisional context build endpoint (T5, S10, D8)."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient

from advisor_api_support import context_payload, seed_filter_corpus
from context_engine_support import add_memory, open_database
from mnemora.api import create_app
from mnemora.config.settings import Settings


@pytest.fixture
def client(tmp_settings: Settings) -> Iterator[TestClient]:
    app = create_app(tmp_settings)
    with TestClient(app, base_url="http://127.0.0.1") as test_client:
        yield test_client


def _memory_ids(package: dict[str, Any]) -> set[str]:
    ids: set[str] = set()
    for items in package["items_by_section"].values():
        for item in items:
            memory_id = item["provenance"]["memory_id"]
            if memory_id is not None:
                ids.add(str(memory_id))
    return ids


def test_context_build_returns_package_and_filters_distractors(
    client: TestClient, tmp_settings: Settings
) -> None:
    seeded = seed_filter_corpus(tmp_settings)

    response = client.post("/v1/context/build", json=context_payload())

    assert response.status_code == 200, response.text
    body = response.json()
    assert set(body) == {"package", "diagnostics"}
    package = body["package"]
    assert set(package) == {
        "items_by_section",
        "citations",
        "budget",
        "recoverable_pointers",
        "algorithm_version",
        "pip_version",
        "context_hash",
    }
    assert package["algorithm_version"] == "context-engine-v2"
    assert package["pip_version"] == 1
    assert len(package["context_hash"]) == 64
    assert _memory_ids(package) == {seeded["active_session"], seeded["active_doc"]}
    for forbidden in (
        "other project distractor",
        "other tenant distractor",
        "uncertain claim",
        "deprecated note",
        seeded["other_project"],
        seeded["other_tenant"],
        seeded["uncertain"],
        seeded["deprecated"],
    ):
        assert forbidden not in response.text
    budget = package["budget"]
    assert budget["budget_bytes"] == 32768
    assert budget["bytes_used"] <= budget["budget_bytes"]
    assert budget["token_estimate"] == budget["bytes_used"] // 4
    assert budget["token_estimate_is_estimate"] is True
    assert budget["truncated"] is False
    assert package["citations"]
    diagnostics = body["diagnostics"]
    assert diagnostics["algorithm_version"] == "context-engine-v2"
    assert diagnostics["scope_violations_dropped"] == 0
    tokens = {item["channel"]: item for item in diagnostics["channels"]}
    assert tokens["lexical"]["used"] is True
    assert tokens["semantic"]["used"] is False
    assert tokens["semantic"]["reason"] == "disabled_by_request"


def test_context_build_respects_state_source_and_date_filters(
    client: TestClient, tmp_settings: Settings
) -> None:
    seeded = seed_filter_corpus(tmp_settings)

    uncertain = client.post("/v1/context/build", json=context_payload(state_filter="UNCERTAIN"))
    assert uncertain.status_code == 200, uncertain.text
    uncertain_package = uncertain.json()["package"]
    assert _memory_ids(uncertain_package) == {seeded["uncertain"]}
    facts = uncertain_package["items_by_section"]["UNCERTAIN_FACT"]
    assert facts[0]["text"].startswith("UNCERTAIN: ")

    retired = client.post("/v1/context/build", json=context_payload(state_filter="DEPRECATED"))
    assert retired.status_code == 422, retired.text
    assert set(retired.json()) == {"detail"}

    documented = client.post(
        "/v1/context/build", json=context_payload(source_kinds=["documentation"])
    )
    assert documented.status_code == 200, documented.text
    assert _memory_ids(documented.json()["package"]) == {seeded["active_doc"]}

    dated = client.post(
        "/v1/context/build",
        json=context_payload(
            date_from="2026-02-01T00:00:00+00:00",
            date_to="2026-02-01T23:59:59+00:00",
        ),
    )
    assert dated.status_code == 200, dated.text
    assert _memory_ids(dated.json()["package"]) == {seeded["active_doc"]}


def test_context_build_keeps_semantic_unavailable_without_provider(
    tmp_settings: Settings,
) -> None:
    app = create_app(tmp_settings, embedding_provider_factory=lambda: None)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        seed_filter_corpus(tmp_settings)
        updated = client.put(
            "/v1/projects/proj-1/profile",
            json={"channels": {"lexical": True, "semantic": True, "code": True}},
        )
        assert updated.status_code == 200, updated.text

        response = client.post(
            "/v1/context/build", json=context_payload(channels={"semantic": True})
        )

    assert response.status_code == 200, response.text
    channels = {item["channel"]: item for item in response.json()["diagnostics"]["channels"]}
    assert channels["semantic"]["used"] is False
    assert channels["semantic"]["reason"] == "provider_unavailable"


def test_context_build_enforces_byte_budget_and_reports_truncation(
    client: TestClient, tmp_settings: Settings
) -> None:
    conn = open_database(tmp_settings.database_path)
    try:
        for index in range(12):
            add_memory(
                conn,
                f"wal mode detail {index} " + ("durable storage note " * 20),
                reference=f"ref-long-{index}",
                key=f"long-{index}",
            )
    finally:
        conn.close()

    response = client.post("/v1/context/build", json=context_payload(budget_bytes=2048))

    assert response.status_code == 200, response.text
    package = response.json()["package"]
    budget = package["budget"]
    assert budget["budget_bytes"] == 2048
    assert budget["bytes_used"] <= 2048
    assert budget["truncated"] is True
    assert budget["dropped_items"] >= 1
    assert package["recoverable_pointers"]


@pytest.mark.parametrize(
    "overrides",
    [
        {"project_id": ""},
        {"query": ""},
        {"query": "x" * 2001},
        {"focus_symbols": [f"s{i}" for i in range(21)]},
        {"focus_symbols": ["s" * 513]},
        {"focus_paths": [f"p{i}" for i in range(21)]},
        {"focus_paths": ["p" * 513]},
        {"budget_bytes": 2047},
        {"budget_bytes": 131073},
        {"state_filter": "DELETED"},
        {"source_kinds": [f"kind-{index}" for index in range(11)]},
        {"source_kinds": ["k" * 65]},
        {"source_kinds": ["bad kind!"]},
        {"source_kinds": [""]},
        {"languages": ["python"] * 11},
        {
            "date_from": "2026-02-03T00:00:00+00:00",
            "date_to": "2026-02-01T00:00:00+00:00",
        },
        {"unexpected_field": 1},
    ],
)
def test_context_build_limits_and_unknown_fields_return_422(
    client: TestClient, overrides: dict[str, object]
) -> None:
    response = client.post("/v1/context/build", json=context_payload(**overrides))

    assert response.status_code == 422, response.text
    assert set(response.json()) == {"detail"}
    assert isinstance(response.json()["detail"], str)


def test_context_build_accepts_filter_boundary_values(
    client: TestClient, tmp_settings: Settings
) -> None:
    seed_filter_corpus(tmp_settings)

    response = client.post(
        "/v1/context/build",
        json=context_payload(source_kinds=["session"], languages=["python"]),
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["package"]["items_by_section"] != {}
    assert body["diagnostics"]["channels"]
    at_limit = client.post(
        "/v1/context/build",
        json=context_payload(source_kinds=["s" * 64]),
    )
    assert at_limit.status_code == 200, at_limit.text
