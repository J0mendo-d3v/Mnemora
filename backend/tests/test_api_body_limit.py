"""HTTP body-limit tests for mutation routes beyond capture (S9; D3)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from memory_api_support import counts
from memory_api_support import payload as memory_payload
from mnemora.api import create_app
from mnemora.api.body_limit import DEFAULT_MUTATION_BODY_LIMIT
from mnemora.config.settings import Settings


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("POST", "/v1/memory/ingest"),
        ("PUT", "/v1/projects/demo/code"),
        ("DELETE", "/v1/memory/missing-memory"),
    ],
)
def test_oversized_mutation_body_returns_413_before_routing_and_writes_nothing(
    tmp_path: Path, method: str, path: str
) -> None:
    settings = Settings(database_path=tmp_path / "body-limit.db", sqlite_busy_timeout_ms=1000)
    app = create_app(settings)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        response = client.request(
            method,
            path,
            content=b"x" * (DEFAULT_MUTATION_BODY_LIMIT + 1),
            headers={"Content-Type": "application/json"},
        )

    assert response.status_code == 413, response.text
    assert response.json() == {"detail": "request body too large"}
    assert counts(settings)["memory_items"] == 0


def test_body_at_default_limit_is_parsed_and_invalid_input_returns_422(tmp_path: Path) -> None:
    settings = Settings(database_path=tmp_path / "body-edge.db", sqlite_busy_timeout_ms=1000)
    app = create_app(settings)
    body = b"{" + b" " * (DEFAULT_MUTATION_BODY_LIMIT - 1)
    assert len(body) == DEFAULT_MUTATION_BODY_LIMIT
    with TestClient(app, base_url="http://127.0.0.1") as client:
        response = client.post(
            "/v1/memory/ingest",
            content=body,
            headers={"Content-Type": "application/json"},
        )

    assert response.status_code == 422, response.text
    assert counts(settings)["memory_items"] == 0


def test_unlisted_mutation_routes_accept_legitimate_payload_sizes(tmp_path: Path) -> None:
    settings = Settings(database_path=tmp_path / "legit-body.db", sqlite_busy_timeout_ms=1000)
    app = create_app(settings)
    root = tmp_path / "project-root"
    root.mkdir()
    extra_ignores = [f"generated/{index:05d}/" + "segment-" * 40 for index in range(1700)]
    code_payload = {
        "root": str(root),
        "languages": ["python"],
        "extra_ignores": extra_ignores,
    }
    code_size = len(json.dumps(code_payload).encode())
    assert DEFAULT_MUTATION_BODY_LIMIT // 2 < code_size < DEFAULT_MUTATION_BODY_LIMIT

    content = "wal mode durable storage detail " * 26000
    ingest_payload = memory_payload(content=content, idempotency_key="key-large")
    assert len(json.dumps(ingest_payload).encode()) < DEFAULT_MUTATION_BODY_LIMIT

    explore_payload = {
        "query": "q" * 2000,
        "focus_symbols": [f"s{index}-" + "s" * 500 for index in range(20)],
        "focus_paths": [f"src/dir{index}/" + "a" * 498 for index in range(20)],
    }
    assert len(json.dumps(explore_payload).encode()) < DEFAULT_MUTATION_BODY_LIMIT

    evaluate_payload = {
        "project_id": "proj-1",
        "question": "q" * 4000,
        "alternatives": [
            {
                "id": f"alt-{index}",
                "title": "t" * 200,
                "description": "d" * 2000,
            }
            for index in range(10)
        ],
    }
    assert len(json.dumps(evaluate_payload).encode()) < DEFAULT_MUTATION_BODY_LIMIT

    context_payload = {
        "project_id": "proj-1",
        "query": "q" * 2000,
        "focus_symbols": explore_payload["focus_symbols"],
        "focus_paths": explore_payload["focus_paths"],
    }
    assert len(json.dumps(context_payload).encode()) < DEFAULT_MUTATION_BODY_LIMIT

    with TestClient(app, base_url="http://127.0.0.1") as client:
        code = client.put("/v1/projects/demo/code", json=code_payload)
        assert code.status_code == 200, code.text
        assert len(code.json()["extra_ignores"]) == len(extra_ignores)

        ingest = client.post("/v1/memory/ingest", json=ingest_payload)
        assert ingest.status_code == 201, ingest.text

        explore = client.post("/v1/projects/demo/code/explore", json=explore_payload)
        assert explore.status_code == 200, explore.text

        evaluate = client.post("/v1/advisor/evaluate", json=evaluate_payload)
        assert evaluate.status_code == 200, evaluate.text

        context = client.post("/v1/context/build", json=context_payload)
        assert context.status_code == 200, context.text

        profile = client.put("/v1/projects/proj-1/profile", json={})
        assert profile.status_code == 200, profile.text
