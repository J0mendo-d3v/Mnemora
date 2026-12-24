"""HTTP-level tests for outcome feedback and reflection (T16, S10)."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from memory_api_support import connection, payload
from mnemora.api import create_app
from mnemora.config.settings import Settings

API_TOKEN = "fixture-api-token-1234"
HUMAN_TOKEN = "fixture-human-token-1234"
SECRET = "sk-abcdefghijklmnopqrstuvwx"


@pytest.fixture
def client(tmp_settings: Settings) -> Iterator[TestClient]:
    app = create_app(tmp_settings)
    with TestClient(app, base_url="http://127.0.0.1") as test_client:
        yield test_client


def _ingest(
    client: TestClient,
    content: str = "Deploy uses WAL mode",
    *,
    key: str = "key-1",
    headers: dict[str, str] | None = None,
    confidence: str = "HIGH",
    project_id: str = "proj-1",
) -> str:
    response = client.post(
        "/v1/memory/ingest",
        json=payload(
            content=content,
            idempotency_key=key,
            confidence=confidence,
            project_id=project_id,
        ),
        headers=headers,
    )
    assert response.status_code == 201, response.text
    return str(response.json()["memory_id"])


def _promote(
    client: TestClient,
    memory_id: str,
    *,
    headers: dict[str, str] | None = None,
    project_id: str = "proj-1",
) -> None:
    response = client.post(
        f"/v1/memory/{memory_id}/promote",
        params={"project_id": project_id},
        json={"actor": "reviewer", "reason": "reviewed", "idempotency_key": f"p-{memory_id}"},
        headers=headers,
    )
    assert response.status_code == 200, response.text


def _feedback(
    client: TestClient,
    memory_id: str,
    *,
    session_id: str = "session-1",
    outcome: str = "useful",
    content: str | None = None,
    headers: dict[str, str] | None = None,
    extra: dict[str, object] | None = None,
    project_id: str = "proj-1",
    tenant_id: str | None = None,
):
    body: dict[str, object] = {
        "session_id": session_id,
        "outcome": outcome,
        "actor": "developer",
    }
    if content is not None:
        body["content"] = content
    if extra is not None:
        body.update(extra)
    params: dict[str, str] = {"project_id": project_id}
    if tenant_id is not None:
        params["tenant_id"] = tenant_id
    return client.post(
        f"/v1/memory/{memory_id}/feedback",
        params=params,
        json=body,
        headers=headers,
    )


def _count(settings: Settings, table: str) -> int:
    with connection(settings) as conn:
        row = conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()
        assert row is not None
        return int(row[0])


def _snapshot(settings: Settings) -> dict[str, int]:
    return {
        table: _count(settings, table)
        for table in (
            "memory_feedback",
            "memory_events",
            "memory_proposals",
            "memory_versions",
            "audit_events",
        )
    }


def test_feedback_endpoint_records_once_and_replays_without_new_rows(
    client: TestClient, tmp_settings: Settings
) -> None:
    memory = _ingest(client)
    _promote(client, memory)
    before_events = _count(tmp_settings, "memory_events")

    first = _feedback(client, memory)
    assert first.status_code == 201, first.text
    body = first.json()
    assert set(body) == {
        "feedback_id",
        "memory_id",
        "tenant_id",
        "project_id",
        "session_id",
        "outcome",
        "source_trust",
        "created_at",
        "replayed",
        "proposal_id",
    }
    assert body["memory_id"] == memory
    assert body["session_id"] == "session-1"
    assert body["outcome"] == "useful"
    assert body["source_trust"] == "AGENT"
    assert body["replayed"] is False
    assert body["proposal_id"] is None

    replay = _feedback(client, memory)
    assert replay.status_code == 200, replay.text
    assert replay.json()["replayed"] is True
    assert replay.json()["feedback_id"] == body["feedback_id"]
    assert _count(tmp_settings, "memory_feedback") == 1
    assert _count(tmp_settings, "memory_events") == before_events + 1

    other = _feedback(client, memory, session_id="session-2", outcome="dead_end")
    assert other.status_code == 201, other.text
    assert _count(tmp_settings, "memory_feedback") == 2


def test_feedback_endpoint_rejects_invalid_input_without_writes(
    client: TestClient, tmp_settings: Settings
) -> None:
    memory = _ingest(client)
    _promote(client, memory)
    before = _snapshot(tmp_settings)

    declared = _feedback(client, memory, extra={"source_trust": "USER"})
    assert declared.status_code == 422, declared.text
    declared_weight = _feedback(client, memory, extra={"human": True, "weight": 10})
    assert declared_weight.status_code == 422, declared_weight.text
    secret = _feedback(
        client,
        memory,
        outcome="corrected",
        content=f"replace {SECRET}",
    )
    assert secret.status_code == 422, secret.text
    assert SECRET not in secret.text
    missing_content = _feedback(client, memory, outcome="corrected")
    assert missing_content.status_code == 422, missing_content.text
    content_on_useful = _feedback(client, memory, content="not allowed")
    assert content_on_useful.status_code == 422, content_on_useful.text
    bad_outcome = _feedback(client, memory, outcome="bored")
    assert bad_outcome.status_code == 422, bad_outcome.text
    blank_session = _feedback(client, memory, session_id="   ")
    assert blank_session.status_code == 422, blank_session.text
    unknown = _feedback(client, "missing-memory")
    assert unknown.status_code == 404, unknown.text
    assert unknown.json() == {"detail": "memory not found"}
    wrong_project = _feedback(client, memory, project_id="proj-2")
    assert wrong_project.status_code == 404, wrong_project.text
    foreign_tenant = _feedback(client, memory, tenant_id="tenant-b")
    assert foreign_tenant.status_code == 403, foreign_tenant.text
    assert foreign_tenant.json() == {"detail": "tenant not allowed"}
    assert _snapshot(tmp_settings) == before


def test_feedback_endpoint_corrected_creates_one_human_review_proposal(
    client: TestClient, tmp_settings: Settings
) -> None:
    memory = _ingest(client, "Deploy uses MySQL", key="mysql")
    _promote(client, memory)

    first = _feedback(
        client,
        memory,
        outcome="corrected",
        content="Deploy uses PostgreSQL",
    )
    assert first.status_code == 201, first.text
    proposal_id = first.json()["proposal_id"]
    assert proposal_id
    stored = client.get(f"/v1/memory/proposals/{proposal_id}", params={"project_id": "proj-1"})
    assert stored.status_code == 200, stored.text
    proposal = stored.json()
    assert proposal["status"] == "PENDING"
    assert proposal["tier"] == 3
    assert proposal["operations"][0]["op"] == "supersede"
    assert proposal["operations"][0]["content"] == "Deploy uses PostgreSQL"

    replay = _feedback(
        client,
        memory,
        outcome="corrected",
        content="Deploy uses PostgreSQL",
    )
    assert replay.status_code == 200, replay.text
    assert replay.json()["proposal_id"] == proposal_id
    assert _count(tmp_settings, "memory_feedback") == 1
    assert _count(tmp_settings, "memory_proposals") == 1


def test_feedback_uses_server_assigned_human_trust_when_human_credential_is_valid(
    tmp_path: Path,
) -> None:
    settings = Settings(
        database_path=tmp_path / "feedback-auth.db",
        sqlite_busy_timeout_ms=1000,
        allowed_hosts=["127.0.0.1", "localhost", "[::1]", "testserver"],
        api_token=API_TOKEN,
        human_token=HUMAN_TOKEN,
    )
    api_headers = {"Authorization": f"Bearer {API_TOKEN}"}
    human_headers = {**api_headers, "X-Mnemora-Human": HUMAN_TOKEN}
    app = create_app(settings)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        memory = _ingest(client, "Auth feedback fact", key="auth-feedback", headers=api_headers)
        _promote(client, memory, headers=human_headers)

        agent = _feedback(client, memory, session_id="s-agent", headers=api_headers)
        assert agent.status_code == 201, agent.text
        assert agent.json()["source_trust"] == "AGENT"
        human = _feedback(client, memory, session_id="s-human", headers=human_headers)
        assert human.status_code == 201, human.text
        assert human.json()["source_trust"] == "USER"
        wrong = _feedback(
            client,
            memory,
            session_id="s-wrong",
            headers={**api_headers, "X-Mnemora-Human": "wrong-human-token-1234"},
        )
        assert wrong.status_code == 403, wrong.text
        assert wrong.json() == {"detail": "human action requires the human credential"}
        assert _count(settings, "memory_feedback") == 2


def test_feedback_endpoint_is_tenant_isolated_and_search_surfaces_preferred(
    client: TestClient, tmp_settings: Settings
) -> None:
    memory = _ingest(client, "deploy wal mode", key="plain")
    _promote(client, memory)
    other = _ingest(client, "deploy wal mode elsewhere", key="other", project_id="proj-2")
    _promote(client, other, project_id="proj-2")

    for session in ("s1", "s2"):
        assert _feedback(client, memory, session_id=session).status_code == 201

    search = client.get(
        "/v1/memory/search",
        params={"q": "deploy wal mode", "project_id": "proj-1"},
    )
    assert search.status_code == 200, search.text
    results = search.json()["results"]
    assert [item["memory_id"] for item in results] == [memory]
    assert results[0]["preferred"] is True

    other_search = client.get(
        "/v1/memory/search",
        params={"q": "deploy wal mode", "project_id": "proj-2"},
    )
    assert other_search.status_code == 200, other_search.text
    assert [item["memory_id"] for item in other_search.json()["results"]] == [other]
    assert other_search.json()["results"][0]["preferred"] is False


def test_reflect_endpoint_returns_tier_three_proposals_without_human_credential(
    tmp_path: Path,
) -> None:
    settings = Settings(
        database_path=tmp_path / "reflect-api.db",
        sqlite_busy_timeout_ms=1000,
        allowed_hosts=["127.0.0.1", "localhost", "[::1]", "testserver"],
        api_token=API_TOKEN,
        human_token=HUMAN_TOKEN,
    )
    headers = {"Authorization": f"Bearer {API_TOKEN}"}
    app = create_app(settings)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        memory = _ingest(
            client,
            "Reflect API fact",
            key="reflect-api",
            headers=headers,
            confidence="LOW",
        )
        client.post(
            f"/v1/memory/{memory}/promote",
            params={"project_id": "proj-1"},
            json={"actor": "reviewer", "reason": "reviewed", "idempotency_key": "promote-r"},
            headers={**headers, "X-Mnemora-Human": HUMAN_TOKEN},
        )
        for session in ("s1", "s2"):
            assert _feedback(client, memory, session_id=session, headers=headers).status_code == 201

        response = client.post(
            "/v1/memory/proposals/reflect",
            json={"project_id": "proj-1"},
            headers=headers,
        )
        assert response.status_code == 200, response.text
        body = response.json()
        assert set(body) == {"tenant_id", "project_id", "proposals"}
        assert body["tenant_id"] == "default"
        assert body["project_id"] == "proj-1"
        assert len(body["proposals"]) == 1
        assert body["proposals"][0]["origin"] == "reflect"
        assert body["proposals"][0]["tier"] == 3
        assert body["proposals"][0]["status"] == "PENDING"

        repeated = client.post(
            "/v1/memory/proposals/reflect",
            json={"project_id": "proj-1"},
            headers=headers,
        )
        assert repeated.status_code == 200, repeated.text
        assert repeated.json()["proposals"] == []

        invalid = client.post(
            "/v1/memory/proposals/reflect",
            json={"project_id": "proj-1", "tenant_id": "tenant-b"},
            headers=headers,
        )
        assert invalid.status_code == 403, invalid.text
        assert invalid.json() == {"detail": "tenant not allowed"}

        missing = client.post("/v1/memory/proposals/reflect", json={}, headers=headers)
        assert missing.status_code == 422, missing.text
        extra = client.post(
            "/v1/memory/proposals/reflect",
            json={"project_id": "proj-1", "actor": "someone"},
            headers=headers,
        )
        assert extra.status_code == 422, extra.text
