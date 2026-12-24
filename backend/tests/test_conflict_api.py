"""HTTP contract tests for S7 relation detection and proposal review."""

from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient

from memory_api_support import connection, payload
from mnemora.api import create_app
from mnemora.config.settings import Settings
from mnemora.embeddings.fake import FakeEmbeddingProvider
from mnemora.embeddings.profile import EmbeddingProfile

API_TOKEN = "fixture-api-token-1234"
HUMAN_TOKEN = "fixture-human-token-1234"
PROJECT = "proj-1"


def _headers(*, human: bool = False) -> dict[str, str]:
    headers = {"Authorization": f"Bearer {API_TOKEN}"}
    if human:
        headers["X-Mnemora-Human"] = HUMAN_TOKEN
    return headers


def _settings(tmp_path: Path, *, human: bool = False, indexing: bool = False) -> Settings:
    return Settings(
        database_path=tmp_path / "conflict-api.db",
        sqlite_busy_timeout_ms=1000,
        allowed_hosts=["127.0.0.1", "localhost", "[::1]", "testserver"],
        api_token=API_TOKEN,
        human_token=HUMAN_TOKEN if human else None,
        embedding_indexing_enabled=indexing,
    )


def _ingest(
    client: TestClient,
    content: str,
    *,
    key: str,
    timestamp: str,
    topic_key: str | None = None,
    headers: dict[str, str] | None = None,
    project_id: str = PROJECT,
) -> str:
    body = payload(
        content=content,
        idempotency_key=key,
        timestamp=timestamp,
        project_id=project_id,
    )
    if topic_key is not None:
        body["topic_key"] = topic_key
    response = client.post("/v1/memory/ingest", json=body, headers=headers)
    assert response.status_code == 201, response.text
    return str(response.json()["memory_id"])


def _detect(
    client: TestClient,
    *,
    body: dict[str, object] | None = None,
    headers: dict[str, str] | None = None,
):
    payload_body = {"project_id": PROJECT} if body is None else body
    return client.post("/v1/memory/proposals/detect", json=payload_body, headers=headers)


def _decision(
    client: TestClient,
    proposal_id: str,
    action: str,
    *,
    headers: dict[str, str],
    key: str,
):
    return client.post(
        f"/v1/memory/proposals/{proposal_id}/{action}",
        params={"project_id": PROJECT},
        json={"actor": "human-reviewer", "idempotency_key": key},
        headers=headers,
    )


def _table_counts(settings: Settings) -> dict[str, int]:
    tables = (
        "memory_items",
        "memory_versions",
        "memory_evidence",
        "memory_proposals",
        "memory_proposal_decisions",
        "memory_proposal_inverses",
        "audit_events",
    )
    with connection(settings) as conn:
        return {
            table: int(conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])
            for table in tables
        }


def test_detect_route_creates_reviewable_proposal_visible_in_list_and_show(
    tmp_path: Path,
) -> None:
    settings = _settings(tmp_path)
    app = create_app(settings)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        older = _ingest(
            client,
            "la base de datos actual es PostgreSQL",
            key="list-1",
            timestamp="2026-01-02T03:04:05+00:00",
            headers=_headers(),
        )
        newer = _ingest(
            client,
            "la base de datos actual es MySQL",
            key="list-2",
            timestamp="2026-01-02T04:04:05+00:00",
            headers=_headers(),
        )
        before = _table_counts(settings)

        response = _detect(client, headers=_headers())

        assert response.status_code == 200, response.text
        body = response.json()
        assert body["tenant_id"] == "default"
        assert body["project_id"] == PROJECT
        assert len(body["proposals"]) == 1
        proposal = body["proposals"][0]
        assert proposal["status"] == "PENDING"
        assert proposal["tier"] == 3
        assert proposal["origin"] == "reflect"
        assert "same, replaces, or different" in proposal["summary"]
        assert "suggested: replaces" in proposal["summary"]
        assert older in proposal["summary"] and newer in proposal["summary"]
        operation = proposal["operations"][0]
        assert operation["op"] == "supersede"
        assert operation["replacement_memory_id"] == newer
        assert operation["replacement_version_id"]
        after = _table_counts(settings)
        assert after["memory_proposals"] == before["memory_proposals"] + 1
        assert after["memory_items"] == before["memory_items"]
        assert after["memory_evidence"] == before["memory_evidence"]
        assert after["memory_proposal_decisions"] == before["memory_proposal_decisions"]
        assert after["memory_proposal_inverses"] == before["memory_proposal_inverses"]

        listed = client.get(
            "/v1/memory/proposals",
            params={"project_id": PROJECT, "status": "PENDING"},
            headers=_headers(),
        )
        assert listed.status_code == 200, listed.text
        assert [item["id"] for item in listed.json()["proposals"]] == [proposal["id"]]
        shown = client.get(
            f"/v1/memory/proposals/{proposal['id']}",
            params={"project_id": PROJECT},
            headers=_headers(),
        )
        assert shown.status_code == 200, shown.text
        assert shown.json()["operations"][0]["replacement_memory_id"] == newer


def test_detect_route_validates_input_and_leaves_stored_data_unchanged(
    tmp_path: Path,
) -> None:
    settings = _settings(tmp_path)
    app = create_app(settings)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        _ingest(
            client,
            "PostgreSQL 16 con pgvector",
            key="valid-1",
            timestamp="2026-01-02T03:04:05+00:00",
            headers=_headers(),
        )
        _ingest(
            client,
            "PostgreSQL 16 con pgvector,",
            key="valid-2",
            timestamp="2026-01-02T04:04:05+00:00",
            headers=_headers(),
        )
        before = _table_counts(settings)

        for bad_body, expected in (
            ({}, 422),
            ({"project_id": ""}, 422),
            ({"project_id": PROJECT, "extra": "no"}, 422),
            ({"project_id": PROJECT, "tenant_id": "other-tenant"}, 403),
        ):
            response = _detect(client, body=bad_body, headers=_headers())
            assert response.status_code == expected, (bad_body, response.text)

        empty = _detect(
            client,
            body={"project_id": "empty-project"},
            headers=_headers(),
        )
        assert empty.status_code == 200, empty.text
        assert empty.json() == {
            "tenant_id": "default",
            "project_id": "empty-project",
            "proposals": [],
        }
        assert _table_counts(settings) == before


def test_relation_proposal_apply_is_human_only_and_links_existing_replacement(
    tmp_path: Path,
) -> None:
    settings = _settings(tmp_path, human=True)
    app = create_app(settings)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        older = _ingest(
            client,
            "timeout de la conexión es de 2 segundos",
            key="replace-1",
            timestamp="2026-01-02T03:04:05+00:00",
            headers=_headers(),
        )
        newer = _ingest(
            client,
            "timeout de la conexión es de 10 segundos",
            key="replace-2",
            timestamp="2026-01-02T04:04:05+00:00",
            headers=_headers(),
        )
        created = _detect(client, headers=_headers())
        assert created.status_code == 200, created.text
        proposal_id = created.json()["proposals"][0]["id"]
        before = _table_counts(settings)

        denied = _decision(
            client,
            proposal_id,
            "apply",
            headers=_headers(),
            key="apply-relation-agent",
        )
        assert denied.status_code == 403, denied.text
        assert denied.json() == {"detail": "human action requires the human credential"}
        assert _table_counts(settings) == before

        applied = _decision(
            client,
            proposal_id,
            "apply",
            headers=_headers(human=True),
            key="apply-relation-human",
        )
        assert applied.status_code == 200, applied.text
        assert applied.json()["proposal"]["status"] == "APPLIED"
        assert set(applied.json()["changed_memory_ids"]) == {older, newer}
        with connection(settings) as conn:
            old_row = conn.execute(
                "SELECT state, valid_to, superseded_by FROM memory_items WHERE id = ?",
                (older,),
            ).fetchone()
            new_row = conn.execute(
                "SELECT state, valid_to, superseded_by FROM memory_items WHERE id = ?",
                (newer,),
            ).fetchone()
            events = [
                str(row[0])
                for row in conn.execute(
                    "SELECT event_type FROM memory_events WHERE memory_id = ? ORDER BY rowid",
                    (older,),
                ).fetchall()
            ]
        assert old_row is not None and old_row["valid_to"] is not None
        assert old_row["superseded_by"] == newer
        assert new_row is not None and new_row["valid_to"] is None
        assert new_row["superseded_by"] is None
        assert events[-1] == "MEMORY_SUPERSEDED"


def test_merge_relation_never_merges_without_confirmation_and_human_apply_merges(
    tmp_path: Path,
) -> None:
    settings = _settings(tmp_path, human=True)
    app = create_app(settings)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        older = _ingest(
            client,
            "PostgreSQL 16 con pgvector",
            key="merge-1",
            timestamp="2026-01-02T03:04:05+00:00",
            headers=_headers(),
        )
        newer = _ingest(
            client,
            "PostgreSQL 16 con pgvector,",
            key="merge-2",
            timestamp="2026-01-02T04:04:05+00:00",
            headers=_headers(),
        )
        created = _detect(client, headers=_headers())
        assert created.status_code == 200, created.text
        proposal = created.json()["proposals"][0]
        assert proposal["operations"][0]["op"] == "merge"
        with connection(settings) as conn:
            states = {
                str(row["id"]): str(row["state"])
                for row in conn.execute("SELECT id, state FROM memory_items").fetchall()
            }
        assert states == {older: "CANDIDATE", newer: "CANDIDATE"}

        applied = _decision(
            client,
            proposal["id"],
            "apply",
            headers=_headers(human=True),
            key="apply-merge-relation",
        )
        assert applied.status_code == 200, applied.text
        with connection(settings) as conn:
            states = {
                str(row["id"]): str(row["state"])
                for row in conn.execute("SELECT id, state FROM memory_items").fetchall()
            }
        assert states == {older: "DEPRECATED", newer: "CANDIDATE"}


def test_reject_relation_proposal_is_human_only_and_changes_no_memory(
    tmp_path: Path,
) -> None:
    settings = _settings(tmp_path, human=True)
    app = create_app(settings)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        _ingest(
            client,
            "base de datos actual PostgreSQL",
            key="reject-1",
            timestamp="2026-01-02T03:04:05+00:00",
            headers=_headers(),
            topic_key="database",
        )
        _ingest(
            client,
            "base de datos actual MySQL",
            key="reject-2",
            timestamp="2026-01-02T04:04:05+00:00",
            headers=_headers(),
            topic_key="database",
        )
        created = _detect(client, headers=_headers())
        assert created.status_code == 200, created.text
        proposal_id = created.json()["proposals"][0]["id"]
        before = _table_counts(settings)

        denied = _decision(
            client,
            proposal_id,
            "reject",
            headers=_headers(),
            key="reject-relation-agent",
        )
        assert denied.status_code == 403, denied.text
        assert _table_counts(settings) == before

        rejected = _decision(
            client,
            proposal_id,
            "reject",
            headers=_headers(human=True),
            key="reject-relation-human",
        )
        assert rejected.status_code == 200, rejected.text
        assert rejected.json()["proposal"]["status"] == "REJECTED"
        assert _table_counts(settings)["memory_items"] == before["memory_items"]
        second = _detect(client, headers=_headers())
        assert second.status_code == 200
        assert second.json()["proposals"] == []


class _FixedEmbeddingProvider(FakeEmbeddingProvider):
    def _vector(self, text: str, profile: EmbeddingProfile):
        return super()._vector("fixed-vector", profile)


def test_detect_route_uses_semantic_candidates_when_embeddings_are_active(
    tmp_path: Path,
) -> None:
    settings = _settings(tmp_path, indexing=True)
    app = create_app(settings, embedding_provider_factory=_FixedEmbeddingProvider)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        first = _ingest(
            client,
            "las migraciones se ejecutan en una transacción",
            key="semantic-1",
            timestamp="2026-01-02T03:04:05+00:00",
            headers=_headers(),
        )
        second = _ingest(
            client,
            "el servidor escucha solo en la interfaz local",
            key="semantic-2",
            timestamp="2026-01-02T04:04:05+00:00",
            headers=_headers(),
        )
        created = _detect(client, headers=_headers())
        assert created.status_code == 200, created.text
        proposals = created.json()["proposals"]
        assert len(proposals) == 1
        assert "semantic=true" in proposals[0]["summary"]
        assert set(proposals[0]["base_versions"]) == {first, second}
        assert json.dumps(proposals[0])  # response is JSON-serializable
