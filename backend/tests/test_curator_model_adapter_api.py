"""Acceptance tests for adapter-produced curator model drafts over HTTP (T19b, S15).

The harness runs the model; the backend only hands out the bounded review
request and stores validated model drafts as pending Tier 3 proposals marked
with the model profile. Nothing is applied and nothing can be declared by the
client beyond the profile identity.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from memory_api_support import connection, payload
from mnemora.api import create_app
from mnemora.config.settings import Settings
from mnemora.config.tiering import Tier2AutoApplyConfig
from mnemora.curator.model import (
    MAX_CURATOR_MODEL_CANDIDATES,
    MAX_CURATOR_MODEL_CONTENT_CHARS,
    CuratorModelProfile,
)
from mnemora.curator.model_draft import CURATOR_MODEL_ACTOR
from mnemora.curator.service import CuratorService
from mnemora.infra.sqlite.memory_uow import SqliteMemoryUnitOfWork
from mnemora.memory.authorization import issue_memory_write_capability
from mnemora.memory.entities import MemoryItem, MemoryVersion
from mnemora.memory.enums import Confidence, MemoryState, MemoryType
from mnemora.memory.normalization import content_hash

API_TOKEN = "fixture-api-token-1234"
HUMAN_TOKEN = "fixture-human-token-1234"
PROJECT = "proj-1"
SECRET = "sk-abcdefghijklmnopqrstuvwx"
PROFILE = {
    "provider_id": "harness-provider",
    "model_id": "harness-model",
    "reasoning_effort": "high",
}


def _headers(*, human: bool = False) -> dict[str, str]:
    headers = {"Authorization": f"Bearer {API_TOKEN}"}
    if human:
        headers["X-Mnemora-Human"] = HUMAN_TOKEN
    return headers


def _settings(tmp_path: Path, *, human: bool = False) -> Settings:
    return Settings(
        database_path=tmp_path / "adapter-model-api.db",
        sqlite_busy_timeout_ms=1000,
        allowed_hosts=["127.0.0.1", "localhost", "[::1]", "testserver"],
        api_token=API_TOKEN,
        human_token=HUMAN_TOKEN if human else None,
    )


def _ingest(
    client: TestClient,
    content: str,
    *,
    key: str,
    kind: str = "fact",
    topic_key: str | None = None,
    excerpt: str | None = None,
    headers: dict[str, str] | None = None,
    project_id: str = PROJECT,
) -> str:
    body = payload(
        content=content,
        idempotency_key=key,
        kind=kind,
        project_id=project_id,
    )
    resolved_headers = _headers() if headers is None else headers
    if topic_key is not None:
        body["topic_key"] = topic_key
    if excerpt is not None:
        body["excerpt"] = excerpt
    response = client.post("/v1/memory/ingest", json=body, headers=resolved_headers)
    assert response.status_code == 201, response.text
    return str(response.json()["memory_id"])


def _request_body(memory_id: str, *, profile: dict[str, object] | None = None) -> dict[str, object]:
    return {
        "project_id": PROJECT,
        "memory_id": memory_id,
        "profile": PROFILE if profile is None else profile,
    }


def _draft_body(
    memory_id: str,
    candidate_ids: list[str],
    response: dict[str, object],
    *,
    profile: dict[str, object] | None = None,
) -> dict[str, object]:
    return {
        "project_id": PROJECT,
        "memory_id": memory_id,
        "candidate_ids": candidate_ids,
        "profile": PROFILE if profile is None else profile,
        "response": response,
    }


NOW = datetime(2030, 1, 2, 3, 4, 5, tzinfo=UTC)


def _insert_legacy(settings: Settings, content: str, *, project_id: str = PROJECT) -> str:
    with connection(settings) as conn:
        capability = issue_memory_write_capability()
        with SqliteMemoryUnitOfWork(conn).transaction(capability) as repos:
            item = MemoryItem(
                tenant_id="default",
                project_id=project_id,
                memory_type=MemoryType.PROJECT_MEMORY,
                state=MemoryState.ACTIVE,
                confidence=Confidence.HIGH,
                content_hash=content_hash(content),
                created_at=NOW,
                updated_at=NOW,
            )
            repos.items.add(item)
            version = MemoryVersion(
                tenant_id="default",
                project_id=project_id,
                memory_id=item.id,
                version_number=1,
                content=content,
                content_hash=item.content_hash,
                actor="developer",
                created_at=NOW,
            )
            repos.versions.add(version)
            repos.items.update(item.model_copy(update={"current_version_id": version.id}))
            return item.id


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


def _states(settings: Settings) -> list[tuple[str, str, str | None]]:
    with connection(settings) as conn:
        rows = conn.execute("SELECT id, state, valid_to FROM memory_items ORDER BY id").fetchall()
    return [(str(row["id"]), str(row["state"]), row["valid_to"]) for row in rows]


def _profile_id(profile: dict[str, object]) -> str:
    return CuratorModelProfile(
        provider_id=str(profile["provider_id"]),
        model_id=str(profile["model_id"]),
        reasoning_effort=(
            str(profile["reasoning_effort"])
            if profile.get("reasoning_effort") is not None
            else None
        ),
    ).profile_id


def test_model_request_returns_only_the_bounded_review_request_and_writes_nothing(
    tmp_path: Path,
) -> None:
    settings = _settings(tmp_path)
    app = create_app(settings)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        subject = _ingest(
            client,
            "La base de datos es PostgreSQL " + "detalle " * 400,
            key="subject",
            topic_key="db-engine",
            excerpt="migracion a mysql",
        )
        candidate = _ingest(
            client,
            "La base de datos es PostgreSQL 16 con pgvector",
            key="candidate",
            topic_key="db-engine",
        )
        for index in range(1, 7):
            _ingest(
                client,
                f"La base de datos es PostgreSQL 16 con pgvector {index}",
                key=f"candidate-{index}",
                topic_key="db-engine",
            )
        _ingest(client, "UNRELATED-MARKER el despliegue usa WAL", key="unrelated")
        before = _table_counts(settings)
        before_states = _states(settings)

        exhaustive = client.post(
            "/v1/memory/proposals/model-requests",
            json={
                **_request_body(subject),
                "candidate_ids": [candidate, "c2", "c3", "c4", "c5", "c6"],
            },
            headers=_headers(),
        )
        assert exhaustive.status_code == 422

        response = client.post(
            "/v1/memory/proposals/model-requests",
            json=_request_body(subject),
            headers=_headers(),
        )

        assert response.status_code == 200, response.text
        body = response.json()
        assert body["tenant_id"] == "default"
        assert body["project_id"] == PROJECT
        assert body["profile_id"] == _profile_id(PROFILE)
        request = body["request"]
        assert request["task"] == "draft_memory_relation_proposals"
        assert request["memory"]["memory_id"] == subject
        assert len(request["memory"]["content"]) == MAX_CURATOR_MODEL_CONTENT_CHARS
        assert request["memory"]["content"].endswith("...")
        assert request["memory"]["kind"] == "fact"
        assert request["memory"]["topic_key"] == "db-engine"
        assert 1 <= len(request["candidates"]) <= MAX_CURATOR_MODEL_CANDIDATES
        candidate_ids = {item["memory_id"] for item in request["candidates"]}
        assert subject not in candidate_ids
        assert request["excerpts"] == ["migracion a mysql"]
        sent = json.dumps(request, ensure_ascii=False)
        with connection(settings) as conn:
            all_ids = {
                str(row[0]) for row in conn.execute("SELECT id FROM memory_items").fetchall()
            }
        for excluded in all_ids - {subject} - candidate_ids:
            assert excluded not in sent
        assert _table_counts(settings) == before
        assert _states(settings) == before_states

        explicit = client.post(
            "/v1/memory/proposals/model-requests",
            json={**_request_body(subject), "candidate_ids": [candidate]},
            headers=_headers(),
        )
        assert explicit.status_code == 200, explicit.text
        assert [item["memory_id"] for item in explicit.json()["request"]["candidates"]] == [
            candidate
        ]
        assert _table_counts(settings) == before


def test_model_request_blocks_secrets_before_returning_any_text(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    app = create_app(settings)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        _ingest(client, "La base de datos es PostgreSQL", key="candidate")
        subject = _insert_legacy(settings, f"config DB_PASSWORD={SECRET}")
        before = _table_counts(settings)

        response = client.post(
            "/v1/memory/proposals/model-requests",
            json=_request_body(subject),
            headers=_headers(),
        )

        assert response.status_code == 409, response.text
        assert response.json() == {"detail": "secret_blocked"}
        assert SECRET not in response.text
        assert _table_counts(settings) == before


def test_model_request_without_candidates_is_blocked_and_writes_nothing(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    app = create_app(settings)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        subject = _ingest(client, "UNRELATED-MARKER el despliegue usa WAL", key="alone")
        before = _table_counts(settings)

        response = client.post(
            "/v1/memory/proposals/model-requests",
            json=_request_body(subject),
            headers=_headers(),
        )

        assert response.status_code == 409, response.text
        assert response.json() == {"detail": "no_candidates"}
        assert _table_counts(settings) == before


def test_model_request_validates_scope_profile_and_unknown_memory(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    app = create_app(settings)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        foreign = _ingest(
            client,
            "La base de datos es PostgreSQL",
            key="foreign",
            headers=_headers(),
            project_id="proj-2",
        )
        subject = _ingest(client, "La base de datos es PostgreSQL", key="subject")
        before = _table_counts(settings)

        wrong_tenant = client.post(
            "/v1/memory/proposals/model-requests",
            params={"tenant_id": "other"},
            json=_request_body(subject),
            headers=_headers(),
        )
        assert wrong_tenant.status_code == 403
        missing = client.post(
            "/v1/memory/proposals/model-requests",
            json=_request_body(foreign),
            headers=_headers(),
        )
        assert missing.status_code == 404
        bad_profile = client.post(
            "/v1/memory/proposals/model-requests",
            json=_request_body(subject, profile={"provider_id": "", "model_id": "m"}),
            headers=_headers(),
        )
        assert bad_profile.status_code == 422
        secret_profile = client.post(
            "/v1/memory/proposals/model-requests",
            json=_request_body(subject, profile={"provider_id": SECRET, "model_id": "m"}),
            headers=_headers(),
        )
        assert secret_profile.status_code == 422
        assert SECRET not in secret_profile.text
        extra_field = client.post(
            "/v1/memory/proposals/model-requests",
            json={**_request_body(subject), "origin": "human", "tier": 2},
            headers=_headers(),
        )
        assert extra_field.status_code == 422
        assert _table_counts(settings) == before


def test_profile_id_pins_reasoning_effort_and_is_server_computed(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    app = create_app(settings)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        subject = _ingest(client, "La base de datos es PostgreSQL", key="subject")
        _ingest(client, "La base de datos es MySQL", key="candidate", topic_key="db")

        low = client.post(
            "/v1/memory/proposals/model-requests",
            json=_request_body(subject, profile={**PROFILE, "reasoning_effort": "low"}),
            headers=_headers(),
        )
        high = client.post(
            "/v1/memory/proposals/model-requests",
            json=_request_body(subject, profile={**PROFILE, "reasoning_effort": "high"}),
            headers=_headers(),
        )
        off = client.post(
            "/v1/memory/proposals/model-requests",
            json=_request_body(subject, profile={"provider_id": "p", "model_id": "m"}),
            headers=_headers(),
        )

        assert low.status_code == 200, low.text
        assert high.status_code == 200, high.text
        assert off.status_code == 200, off.text
        assert low.json()["profile_id"] == _profile_id({**PROFILE, "reasoning_effort": "low"})
        assert high.json()["profile_id"] == _profile_id({**PROFILE, "reasoning_effort": "high"})
        assert low.json()["profile_id"] != high.json()["profile_id"]
        assert off.json()["profile_id"] == _profile_id({"provider_id": "p", "model_id": "m"})


def test_model_draft_stores_pending_tier3_proposals_marked_with_profile_and_never_applies(
    tmp_path: Path,
) -> None:
    settings = _settings(tmp_path)
    app = create_app(settings)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        candidate = _ingest(
            client,
            "La base de datos es PostgreSQL",
            key="db-1",
            topic_key="db-engine",
        )
        subject = _ingest(
            client,
            "La base de datos es MySQL",
            key="db-2",
            topic_key="db-engine",
        )
        before_states = _states(settings)
        before = _table_counts(settings)

        response = client.post(
            "/v1/memory/proposals/model-drafts",
            json=_draft_body(
                subject,
                [candidate],
                {
                    "relations": [
                        {
                            "memory_id": candidate,
                            "relation": "replaces",
                            "reason": "la base migro de PostgreSQL a MySQL",
                        }
                    ],
                    "kind": "decision",
                    "topic_key": "db-engine",
                },
            ),
            headers=_headers(),
        )

        assert response.status_code == 201, response.text
        body = response.json()
        assert body["tenant_id"] == "default"
        assert body["project_id"] == PROJECT
        assert len(body["proposals"]) == 1
        proposal = body["proposals"][0]
        assert proposal["origin"] == "reflect"
        assert proposal["status"] == "PENDING"
        assert proposal["tier"] == 3
        assert proposal["decided_at"] is None and proposal["decided_by"] is None
        profile_id = _profile_id(PROFILE)
        assert profile_id in proposal["summary"]
        assert candidate in proposal["summary"] and subject in proposal["summary"]
        operation = proposal["operations"][0]
        assert operation["op"] == "supersede"
        assert operation["memory_id"] == candidate
        assert operation["replacement_memory_id"] == subject
        assert operation["kind"] == "decision"
        assert operation["topic_key"] == "db-engine"
        assert operation["reason"] == "la base migro de PostgreSQL a MySQL"

        after = _table_counts(settings)
        assert after["memory_proposals"] == before["memory_proposals"] + 1
        assert after["memory_proposal_decisions"] == before["memory_proposal_decisions"]
        assert after["memory_proposal_inverses"] == before["memory_proposal_inverses"]
        assert _states(settings) == before_states
        with connection(settings) as conn:
            audit = conn.execute(
                "SELECT actor, payload FROM audit_events ORDER BY created_at, rowid"
            ).fetchone()
        assert audit is not None
        assert audit["actor"] == CURATOR_MODEL_ACTOR
        marker = json.loads(str(audit["payload"]))
        assert marker["model_profile"] == profile_id
        assert marker["origin"] == "reflect"


def test_same_relation_drafts_a_merge_but_final_tier_is_always_3(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    app = create_app(settings)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        subject = _ingest(client, "PostgreSQL 16 con pgvector", key="dup-1")
        candidate = _ingest(client, "PostgreSQL 16 con pgvector,", key="dup-2")
        before_states = _states(settings)

        response = client.post(
            "/v1/memory/proposals/model-drafts",
            json=_draft_body(
                subject,
                [candidate],
                {
                    "relations": [
                        {"memory_id": candidate, "relation": "same", "reason": "same fact"}
                    ]
                },
            ),
            headers=_headers(),
        )

        assert response.status_code == 201, response.text
        proposal = response.json()["proposals"][0]
        assert proposal["tier"] == 3
        assert proposal["status"] == "PENDING"
        assert proposal["operations"][0]["op"] == "merge"
        assert proposal["operations"][0]["memory_id"] == subject
        assert _states(settings) == before_states


def test_model_draft_never_auto_applies_even_with_tier2_enabled(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = _settings(tmp_path)
    app = create_app(settings)

    def _tier2_curator(connection, **kwargs):
        return CuratorService(
            SqliteMemoryUnitOfWork(connection),
            tier2_config=Tier2AutoApplyConfig.from_pairs([("default", PROJECT)]),
        )

    monkeypatch.setattr("mnemora.infra.sqlite.memory_curator.build_memory_curator", _tier2_curator)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        subject = _ingest(client, "PostgreSQL 16 con pgvector", key="dup-1")
        candidate = _ingest(client, "PostgreSQL 16 con pgvector,", key="dup-2")
        before_states = _states(settings)

        response = client.post(
            "/v1/memory/proposals/model-drafts",
            json=_draft_body(
                subject,
                [candidate],
                {
                    "relations": [
                        {"memory_id": candidate, "relation": "same", "reason": "same fact"}
                    ]
                },
            ),
            headers=_headers(),
        )

        assert response.status_code == 201, response.text
        proposal = response.json()["proposals"][0]
        assert proposal["status"] == "PENDING"
        assert proposal["tier"] == 3
        assert _states(settings) == before_states


def test_different_relation_stores_nothing_and_changes_nothing(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    app = create_app(settings)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        subject = _ingest(client, "La base de datos es Oracle", key="db-1", topic_key="db-engine")
        candidate = _ingest(client, "El despliegue usa WAL", key="db-2", topic_key="db-engine")
        before = _table_counts(settings)

        response = client.post(
            "/v1/memory/proposals/model-drafts",
            json=_draft_body(
                subject,
                [candidate],
                {
                    "relations": [
                        {"memory_id": candidate, "relation": "different", "reason": "unrelated"}
                    ]
                },
            ),
            headers=_headers(),
        )

        assert response.status_code == 201, response.text
        assert response.json()["proposals"] == []
        assert _table_counts(settings) == before


@pytest.mark.parametrize(
    "response_body",
    [
        {"relations": "not-a-list"},
        {"relations": [{"memory_id": "unknown-id", "relation": "same", "reason": "r"}]},
        {
            "relations": [
                {"memory_id": "candidate", "relation": "same", "reason": "a"},
                {"memory_id": "candidate", "relation": "replaces", "reason": "b"},
            ]
        },
        {"relations": [{"memory_id": "candidate", "relation": "different"}]},
        {"relations": [{"memory_id": "candidate", "relation": "same", "reason": SECRET}]},
        {"relations": [], "kind": "not-a-kind"},
        {"relations": [], "kind": "fact", "topic_key": "password=hunter2hunter2"},
        {"relations": [], "kind": "fact", "unknown": True},
        {"relations": [{"memory_id": "candidate", "relation": "same", "reason": "r", "extra": 1}]},
    ],
)
def test_invalid_model_response_is_rejected_and_writes_nothing(
    tmp_path: Path, response_body: dict[str, object]
) -> None:
    settings = _settings(tmp_path)
    app = create_app(settings)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        subject = _ingest(client, "La base de datos es MySQL", key="db-1")
        candidate = _ingest(client, "La base de datos es PostgreSQL", key="db-2")
        resolved = json.loads(json.dumps(response_body).replace("candidate", candidate))
        before = _table_counts(settings)

        response = client.post(
            "/v1/memory/proposals/model-drafts",
            json=_draft_body(subject, [candidate], resolved),
            headers=_headers(),
        )

        assert response.status_code == 422, response.text
        assert _table_counts(settings) == before


def test_draft_submission_rejects_foreign_candidates_and_declared_trust(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    app = create_app(settings)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        subject = _ingest(client, "La base de datos es MySQL", key="db-1")
        candidate = _ingest(client, "La base de datos es PostgreSQL", key="db-2")
        foreign = _ingest(
            client,
            "La base de datos es PostgreSQL",
            key="db-foreign",
            headers=_headers(),
            project_id="proj-2",
        )
        before = _table_counts(settings)

        foreign_candidate = client.post(
            "/v1/memory/proposals/model-drafts",
            json=_draft_body(
                subject,
                [foreign],
                {"relations": [{"memory_id": foreign, "relation": "same", "reason": "same fact"}]},
            ),
            headers=_headers(),
        )
        assert foreign_candidate.status_code == 404
        assert _table_counts(settings) == before

        declared = client.post(
            "/v1/memory/proposals/model-drafts",
            json={
                **_draft_body(
                    subject,
                    [candidate],
                    {"relations": [{"memory_id": candidate, "relation": "same", "reason": "same"}]},
                ),
                "origin": "human",
                "tier": 2,
                "source_trust": "USER",
            },
            headers=_headers(),
        )
        assert declared.status_code == 422
        assert _table_counts(settings) == before

        bad_profile = client.post(
            "/v1/memory/proposals/model-drafts",
            json=_draft_body(
                subject,
                [candidate],
                {"relations": [{"memory_id": candidate, "relation": "same", "reason": "same"}]},
                profile={"provider_id": "p", "model_id": "m", "reasoning_effort": ""},
            ),
            headers=_headers(),
        )
        assert bad_profile.status_code == 422
        assert _table_counts(settings) == before


def test_agent_drafts_while_apply_and_reject_stay_human_only(tmp_path: Path) -> None:
    settings = _settings(tmp_path, human=True)
    app = create_app(settings)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        candidate = _ingest(
            client,
            "La base de datos es PostgreSQL",
            key="db-1",
            topic_key="db-engine",
            headers=_headers(),
        )
        subject = _ingest(
            client,
            "La base de datos es MySQL",
            key="db-2",
            topic_key="db-engine",
            headers=_headers(),
        )
        _ingest(
            client,
            "El despliegue usa WAL",
            key="db-3",
            headers=_headers(),
        )
        before = _table_counts(settings)

        wrong_human = client.post(
            "/v1/memory/proposals/model-drafts",
            json=_draft_body(
                subject,
                [candidate],
                {
                    "relations": [
                        {"memory_id": candidate, "relation": "replaces", "reason": "changed"}
                    ]
                },
            ),
            headers={
                "Authorization": f"Bearer {API_TOKEN}",
                "X-Mnemora-Human": "wrong-human-token-1234",
            },
        )
        assert wrong_human.status_code == 403
        assert wrong_human.json() == {"detail": "human action requires the human credential"}
        assert _table_counts(settings) == before

        drafted = client.post(
            "/v1/memory/proposals/model-drafts",
            json=_draft_body(
                subject,
                [candidate],
                {
                    "relations": [
                        {"memory_id": candidate, "relation": "replaces", "reason": "changed"}
                    ]
                },
            ),
            headers=_headers(),
        )
        assert drafted.status_code == 201, drafted.text
        proposal_id = str(drafted.json()["proposals"][0]["id"])

        denied = client.post(
            f"/v1/memory/proposals/{proposal_id}/apply",
            params={"project_id": PROJECT},
            json={"actor": "agent", "idempotency_key": "apply-agent"},
            headers=_headers(),
        )
        assert denied.status_code == 403
        assert denied.json() == {"detail": "human action requires the human credential"}

        applied = client.post(
            f"/v1/memory/proposals/{proposal_id}/apply",
            params={"project_id": PROJECT},
            json={"actor": "human-reviewer", "idempotency_key": "apply-human"},
            headers=_headers(human=True),
        )
        assert applied.status_code == 200, applied.text
        assert applied.json()["proposal"]["status"] == "APPLIED"
        with connection(settings) as conn:
            rows = conn.execute(
                "SELECT id, state, valid_to, superseded_by FROM memory_items"
            ).fetchall()
        by_id = {str(row["id"]): row for row in rows}
        assert by_id[candidate]["valid_to"] is not None
        assert by_id[candidate]["superseded_by"] == subject
        assert by_id[subject]["superseded_by"] is None


def test_agent_without_human_credential_can_still_draft(tmp_path: Path) -> None:
    settings = _settings(tmp_path, human=True)
    app = create_app(settings)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        candidate = _ingest(
            client,
            "La base de datos es PostgreSQL",
            key="db-1",
            headers=_headers(),
        )
        subject = _ingest(
            client,
            "La base de datos es MySQL",
            key="db-2",
            headers=_headers(),
        )

        drafted = client.post(
            "/v1/memory/proposals/model-drafts",
            json=_draft_body(
                subject,
                [candidate],
                {
                    "relations": [
                        {"memory_id": candidate, "relation": "replaces", "reason": "changed"}
                    ]
                },
            ),
            headers=_headers(),
        )

        assert drafted.status_code == 201, drafted.text
        assert drafted.json()["proposals"][0]["status"] == "PENDING"


def test_model_draft_routes_require_the_api_token(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    app = create_app(settings)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        subject = _ingest(client, "La base de datos es MySQL", key="db-1")
        candidate = _ingest(client, "La base de datos es PostgreSQL", key="db-2")
        before = _table_counts(settings)

        request_denied = client.post(
            "/v1/memory/proposals/model-requests",
            json=_request_body(subject),
        )
        draft_denied = client.post(
            "/v1/memory/proposals/model-drafts",
            json=_draft_body(
                subject,
                [candidate],
                {"relations": [{"memory_id": candidate, "relation": "same", "reason": "same"}]},
            ),
        )

        assert request_denied.status_code == 401
        assert draft_denied.status_code == 401
        assert _table_counts(settings) == before


def test_model_request_scopes_explicit_candidate_ids_by_triggers_and_deduplicates(
    tmp_path: Path,
) -> None:
    settings = _settings(tmp_path)
    app = create_app(settings)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        subject = _ingest(client, "La base de datos es MySQL", key="db-1", topic_key="db-engine")
        related = _ingest(
            client, "La base de datos es PostgreSQL", key="db-2", topic_key="db-engine"
        )
        unrelated = _ingest(client, "El despliegue usa WAL", key="db-3")
        before = _table_counts(settings)

        response = client.post(
            "/v1/memory/proposals/model-requests",
            json={
                **_request_body(subject),
                "candidate_ids": [related, unrelated, related],
            },
            headers=_headers(),
        )

        assert response.status_code == 200, response.text
        assert [item["memory_id"] for item in response.json()["request"]["candidates"]] == [related]
        assert _table_counts(settings) == before

        unrelated_only = client.post(
            "/v1/memory/proposals/model-requests",
            json={**_request_body(subject), "candidate_ids": [unrelated]},
            headers=_headers(),
        )
        assert unrelated_only.status_code == 409, unrelated_only.text
        assert unrelated_only.json() == {"detail": "no_candidates"}
        assert _table_counts(settings) == before


def test_model_draft_rejects_relations_for_candidates_not_actually_sent(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    app = create_app(settings)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        subject = _ingest(client, "La base de datos es MySQL", key="db-1", topic_key="db-engine")
        sent = _ingest(client, "La base de datos es PostgreSQL", key="db-2", topic_key="db-engine")
        unrelated = _ingest(client, "El despliegue usa WAL", key="db-3")
        before = _table_counts(settings)

        response = client.post(
            "/v1/memory/proposals/model-drafts",
            json=_draft_body(
                subject,
                [sent, unrelated],
                {
                    "relations": [
                        {"memory_id": unrelated, "relation": "same", "reason": "same fact"}
                    ]
                },
            ),
            headers=_headers(),
        )

        assert response.status_code == 422, response.text
        assert _table_counts(settings) == before

        duplicated = client.post(
            "/v1/memory/proposals/model-drafts",
            json=_draft_body(
                subject,
                [sent],
                {
                    "relations": [
                        {"memory_id": sent, "relation": "same", "reason": "first"},
                        {"memory_id": sent, "relation": "replaces", "reason": "second"},
                    ]
                },
            ),
            headers=_headers(),
        )
        assert duplicated.status_code == 422, duplicated.text
        assert _table_counts(settings) == before


def test_model_draft_retry_does_not_duplicate_proposals_and_stores_all_or_nothing(
    tmp_path: Path,
) -> None:
    settings = _settings(tmp_path)
    app = create_app(settings)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        subject = _ingest(client, "La base de datos es MySQL", key="db-1", topic_key="db-engine")
        candidate = _ingest(
            client, "La base de datos es PostgreSQL", key="db-2", topic_key="db-engine"
        )
        before = _table_counts(settings)
        body = _draft_body(
            subject,
            [candidate],
            {"relations": [{"memory_id": candidate, "relation": "replaces", "reason": "changed"}]},
        )

        first = client.post("/v1/memory/proposals/model-drafts", json=body, headers=_headers())
        assert first.status_code == 201, first.text
        after_first = _table_counts(settings)
        assert after_first["memory_proposals"] == before["memory_proposals"] + 1

        retry = client.post("/v1/memory/proposals/model-drafts", json=body, headers=_headers())
        assert retry.status_code == 409, retry.text
        assert retry.json() == {"detail": "no_candidates"}
        assert _table_counts(settings) == after_first
