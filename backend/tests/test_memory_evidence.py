"""Acceptance tests for textual evidence excerpts and distinct-session counting (S6)."""

from __future__ import annotations

import json
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from memory_api_support import connection, counts, payload
from mnemora.api import create_app
from mnemora.config.settings import Settings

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
    session_id: str = "session-1",
    artifact_ref: str = "artifact-1",
    excerpt: str | None = None,
):
    body = payload(
        content=content,
        idempotency_key=key,
        session_id=session_id,
        artifact_ref=artifact_ref,
        evidence_refs=[artifact_ref],
    )
    if excerpt is not None:
        body["excerpt"] = excerpt
    return client.post("/v1/memory/ingest", json=body)


def _promote(client: TestClient, memory_id: str) -> None:
    response = client.post(
        f"/v1/memory/{memory_id}/promote",
        params={"project_id": "proj-1"},
        json={"actor": "reviewer", "reason": "reviewed", "idempotency_key": f"p-{memory_id}"},
    )
    assert response.status_code == 200, response.text


def _version_id(client: TestClient, memory_id: str) -> str:
    response = client.get(f"/v1/memory/{memory_id}", params={"project_id": "proj-1"})
    assert response.status_code == 200, response.text
    return str(response.json()["version_id"])


def test_ingest_stores_excerpt_and_omits_it_from_search_detail_and_context(
    client: TestClient, tmp_settings: Settings
) -> None:
    excerpt = f"quote-{'x' * 494}"
    assert len(excerpt) == 500
    created = _ingest(client, excerpt=excerpt)
    assert created.status_code == 201, created.text
    memory_id = str(created.json()["memory_id"])
    _promote(client, memory_id)

    with connection(tmp_settings) as conn:
        rows = conn.execute(
            "SELECT excerpt FROM memory_evidence WHERE memory_id = ? ORDER BY id", (memory_id,)
        ).fetchall()
    assert [str(row["excerpt"]) for row in rows] == [excerpt]

    detail = client.get(f"/v1/memory/{memory_id}", params={"project_id": "proj-1"})
    assert detail.status_code == 200, detail.text
    assert excerpt not in json.dumps(detail.json())

    search = client.get(
        "/v1/memory/search",
        params={"q": "Deploy WAL", "project_id": "proj-1"},
    )
    assert search.status_code == 200, search.text
    assert [item["memory_id"] for item in search.json()["results"]] == [memory_id]
    assert excerpt not in json.dumps(search.json())

    context = client.post(
        "/v1/context/build",
        json={"project_id": "proj-1", "query": "Deploy WAL mode"},
    )
    assert context.status_code == 200, context.text
    assert memory_id in json.dumps(context.json())
    assert excerpt not in json.dumps(context.json())


@pytest.mark.parametrize(
    "excerpt",
    ["x" * 501, f"my key is {SECRET}"],
    ids=["too-long", "secret"],
)
def test_ingest_rejects_invalid_excerpt_and_writes_nothing(
    client: TestClient, tmp_settings: Settings, excerpt: str
) -> None:
    before = counts(tmp_settings)

    response = _ingest(client, excerpt=excerpt)

    assert response.status_code == 422, response.text
    if excerpt.startswith("my key"):
        assert response.json() == {"detail": "content looks like a secret and cannot be ingested"}
    else:
        assert "excerpt" in response.json()["detail"]
    assert counts(tmp_settings) == before


def test_duplicate_ingest_counts_evidence_per_distinct_session_not_reference(
    client: TestClient, tmp_settings: Settings
) -> None:
    first = _ingest(
        client,
        key="s1-a",
        session_id="session-1",
        artifact_ref="artifact-1",
        excerpt="first session quote",
    )
    assert first.status_code == 201, first.text
    memory_id = str(first.json()["memory_id"])
    repeated = _ingest(
        client,
        key="s1-b",
        session_id="session-1",
        artifact_ref="artifact-1",
        excerpt="same session repeated",
    )
    assert repeated.status_code == 200, repeated.text
    other = _ingest(
        client,
        key="s2-a",
        session_id="session-2",
        artifact_ref="artifact-1",
        excerpt="second session quote",
    )
    assert other.status_code == 200, other.text

    with connection(tmp_settings) as conn:
        evidence = conn.execute(
            "SELECT source_id, reference, excerpt FROM memory_evidence "
            "WHERE memory_id = ? ORDER BY created_at, rowid",
            (memory_id,),
        ).fetchall()
        sources = conn.execute(
            "SELECT id, session_id FROM memory_sources WHERE memory_id = ? ORDER BY session_id",
            (memory_id,),
        ).fetchall()
    assert [str(row["session_id"]) for row in sources] == ["session-1", "session-2"]
    by_source = {str(row["id"]): str(row["session_id"]) for row in sources}
    assert [(by_source[str(row["source_id"])], str(row["reference"])) for row in evidence] == [
        ("session-1", "artifact-1"),
        ("session-2", "artifact-1"),
    ]
    assert {str(row["excerpt"]) for row in evidence} == {
        "first session quote",
        "second session quote",
    }


def test_proposal_operations_carry_excerpt_and_apply_stores_it_with_evidence(
    client: TestClient, tmp_settings: Settings
) -> None:
    target = str(
        _ingest(client, content="existing fact", key="target", excerpt="existing quote").json()[
            "memory_id"
        ]
    )
    _promote(client, target)
    version = _version_id(client, target)

    bad_length = client.post(
        "/v1/memory/proposals",
        json={
            "project_id": "proj-1",
            "summary": "bad length",
            "actor": "agent-1",
            "operations": [{"op": "create", "content": "new fact", "excerpt": "y" * 501}],
        },
    )
    assert bad_length.status_code == 422, bad_length.text
    bad_secret = client.post(
        "/v1/memory/proposals",
        json={
            "project_id": "proj-1",
            "summary": "bad secret",
            "actor": "agent-1",
            "operations": [{"op": "create", "content": "new fact", "excerpt": f"leak {SECRET}"}],
        },
    )
    assert bad_secret.status_code == 422, bad_secret.text
    with connection(tmp_settings) as conn:
        assert int(conn.execute("SELECT COUNT(*) FROM memory_proposals").fetchone()[0]) == 0

    created = client.post(
        "/v1/memory/proposals",
        json={
            "project_id": "proj-1",
            "summary": "evidence review",
            "actor": "agent-1",
            "operations": [
                {
                    "op": "create",
                    "content": "new fact",
                    "artifact_ref": "artifact-new",
                    "evidence_refs": ["artifact-new"],
                    "excerpt": "reviewed proposal quote",
                },
                {
                    "op": "reinforce",
                    "memory_id": target,
                    "version_id": version,
                    "reason": "corroborated",
                    "evidence_ref": "artifact-2",
                    "excerpt": "reinforced quote",
                },
            ],
        },
    )
    assert created.status_code == 201, created.text
    proposal = created.json()
    operations = proposal["operations"]
    assert operations[0]["excerpt"] == "reviewed proposal quote"
    assert operations[1]["excerpt"] == "reinforced quote"
    fetched = client.get(f"/v1/memory/proposals/{proposal['id']}", params={"project_id": "proj-1"})
    assert fetched.status_code == 200, fetched.text
    assert fetched.json()["operations"][0]["excerpt"] == "reviewed proposal quote"

    applied = client.post(
        f"/v1/memory/proposals/{proposal['id']}/apply",
        params={"project_id": "proj-1"},
        json={"actor": "reviewer", "idempotency_key": "apply-evidence"},
    )
    assert applied.status_code == 200, applied.text
    created_id = str(applied.json()["changed_memory_ids"][0])
    with connection(tmp_settings) as conn:
        rows = conn.execute(
            "SELECT memory_id, reference, excerpt FROM memory_evidence "
            "WHERE excerpt IN ('reviewed proposal quote', 'reinforced quote') "
            "ORDER BY excerpt"
        ).fetchall()
    assert {(str(row["memory_id"]), str(row["excerpt"])) for row in rows} == {
        (created_id, "reviewed proposal quote"),
        (target, "reinforced quote"),
    }


def test_advisor_confidence_counts_evidence_by_distinct_session(
    client: TestClient, tmp_settings: Settings
) -> None:
    memory_ids: list[str] = []
    for index in range(3):
        created = _ingest(
            client,
            content=f"sqlite wal note {index}",
            key=f"note-{index}",
            session_id="session-1",
            artifact_ref=f"artifact-{index}",
            excerpt=f"session one quote {index}",
        )
        assert created.status_code == 201, created.text
        memory_id = str(created.json()["memory_id"])
        _promote(client, memory_id)
        memory_ids.append(memory_id)

    def evaluate() -> str:
        response = client.post(
            "/v1/advisor/evaluate",
            json={
                "project_id": "proj-1",
                "question": "Should we use sqlite?",
                "alternatives": [
                    {"id": "a1", "title": "sqlite", "description": "use sqlite storage"}
                ],
            },
        )
        assert response.status_code == 200, response.text
        return str(response.json()["dictamen"]["confidence"])

    # Three active notes, but all evidence comes from one session: not HIGH.
    assert evaluate() == "MEDIUM"

    duplicate = _ingest(
        client,
        content="sqlite wal note 0",
        key="note-0-session-2",
        session_id="session-2",
        artifact_ref="artifact-0",
        excerpt="second session corroboration",
    )
    assert duplicate.status_code == 200, duplicate.text
    assert duplicate.json()["memory_id"] == memory_ids[0]

    assert evaluate() == "HIGH"


def test_supersede_accepts_excerpt_and_stores_it_with_the_new_evidence(
    client: TestClient, tmp_settings: Settings
) -> None:
    previous = _ingest(
        client,
        "old decision fact",
        key="old-decision",
        excerpt="old quote",
    )
    memory_id = str(previous.json()["memory_id"])
    _promote(client, memory_id)
    body = payload(
        content="new decision fact",
        idempotency_key="new-decision",
        session_id="session-2",
        artifact_ref="artifact-2",
        evidence_refs=["artifact-2"],
    )
    body.pop("project_id")
    body.pop("tenant_id")
    body.update(
        {
            "since": "2026-03-01T00:00:00+00:00",
            "reason": "changed",
            "excerpt": "superseded quote",
        }
    )
    response = client.post(
        f"/v1/memory/{memory_id}/supersede",
        params={"project_id": "proj-1"},
        json=body,
    )
    assert response.status_code == 200, response.text
    new_id = str(response.json()["new_memory_id"])
    with connection(tmp_settings) as conn:
        row = conn.execute(
            "SELECT excerpt FROM memory_evidence WHERE memory_id = ?", (new_id,)
        ).fetchone()
    assert row is not None and str(row["excerpt"]) == "superseded quote"
