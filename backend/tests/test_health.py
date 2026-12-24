"""Contract tests for the `/health` endpoint."""

import httpx
import pytest
from fastapi.testclient import TestClient

import mnemora
from mnemora.api import create_app
from mnemora.config.settings import Settings


def test_health_returns_typed_status_payload(tmp_settings: Settings) -> None:
    app = create_app(tmp_settings)

    with TestClient(app, base_url="http://127.0.0.1") as client:
        response = client.get("/health")

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["version"] == mnemora.__version__
    assert isinstance(body["uptime_seconds"], float)
    assert body["uptime_seconds"] >= 0.0


@pytest.mark.asyncio
async def test_health_is_served_without_database_dependency(tmp_settings: Settings) -> None:
    app = create_app(tmp_settings)

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1") as client:
        response = await client.get("/health")

    assert response.status_code == 200
    assert response.json()["status"] == "ok"
