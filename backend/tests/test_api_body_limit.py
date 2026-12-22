"""HTTP body-limit tests for mutation routes beyond capture (S9; D3)."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from memory_api_support import counts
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
    with TestClient(app) as client:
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
    with TestClient(app) as client:
        response = client.post(
            "/v1/memory/ingest",
            content=body,
            headers={"Content-Type": "application/json"},
        )

    assert response.status_code == 422, response.text
    assert counts(settings)["memory_items"] == 0
