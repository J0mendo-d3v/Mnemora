"""Acceptance tests for delete by origin and physical-delete text cleanup (S6, S12)."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from memory_api_support import connection, curator, payload
from mnemora.api import create_app
from mnemora.config.settings import Settings
from mnemora.memory.enums import Confidence, MemoryType
from mnemora.memory.ingest import IngestRequest
from mnemora.memory.normalization import content_hash

API_TOKEN = "fixture-api-token-1234"
HUMAN_TOKEN = "fixture-human-token-1234"
ORIGIN_TABLES = (
    "memory_items",
    "memory_versions",
    "memory_sources",
    "memory_evidence",
    "memory_events",
    "memory_fts",
    "memory_supersede_idempotency",
    "memory_origin_delete_idempotency",
    "memory_proposals",
    "memory_proposal_decisions",
    "advisor_verdicts",
    "advisor_verdict_evidence",
    "audit_events",
)


@pytest.fixture
def client(tmp_settings: Settings) -> Iterator[TestClient]:
    app = create_app(tmp_settings)
    with TestClient(app, base_url="http://127.0.0.1") as test_client:
        yield test_client


def _ingest(
    client: TestClient,
    content: str,
    *,
    key: str,
    session_id: str = "session-1",
    artifact_ref: str = "artifact-1",
    excerpt: str | None = None,
    kind: str = "fact",
    project_id: str = "proj-1",
    headers: dict[str, str] | None = None,
) -> str:
    body = payload(
        content=content,
        idempotency_key=key,
        session_id=session_id,
        artifact_ref=artifact_ref,
        evidence_refs=[artifact_ref],
        project_id=project_id,
        kind=kind,
    )
    if excerpt is not None:
        body["excerpt"] = excerpt
    response = client.post("/v1/memory/ingest", json=body, headers=headers)
    assert response.status_code in {200, 201}, response.text
    return str(response.json()["memory_id"])


def _promote(
    client: TestClient,
    memory_id: str,
    *,
    headers: dict[str, str] | None = None,
) -> None:
    response = client.post(
        f"/v1/memory/{memory_id}/promote",
        params={"project_id": "proj-1"},
        json={"actor": "reviewer", "reason": "reviewed", "idempotency_key": f"p-{memory_id}"},
        headers=headers,
    )
    assert response.status_code == 200, response.text


def _version_id(client: TestClient, memory_id: str) -> str:
    response = client.get(f"/v1/memory/{memory_id}", params={"project_id": "proj-1"})
    assert response.status_code == 200, response.text
    return str(response.json()["version_id"])


def _proposal(client: TestClient, operations: list[dict[str, object]], summary: str):
    return client.post(
        "/v1/memory/proposals",
        json={
            "project_id": "proj-1",
            "summary": summary,
            "actor": "agent-1",
            "operations": operations,
        },
    )


def _evaluate(client: TestClient, question: str) -> str:
    response = client.post(
        "/v1/advisor/evaluate",
        json={"project_id": "proj-1", "question": question},
    )
    assert response.status_code == 200, response.text
    return str(response.json()["verdict_id"])


def _origin_delete(
    client: TestClient,
    session_id: str,
    *,
    actor: str = "human-reviewer",
    reason: str = "remove this session",
    key: str = "origin-key-1",
    project_id: str = "proj-1",
    tenant_id: str | None = None,
    headers: dict[str, str] | None = None,
):
    params: dict[str, str] = {"project_id": project_id}
    if tenant_id is not None:
        params["tenant_id"] = tenant_id
    return client.request(
        "DELETE",
        f"/v1/memory/origin/{session_id}",
        params=params,
        json={"actor": actor, "reason": reason, "idempotency_key": key},
        headers=headers,
    )


def _snapshot(settings: Settings) -> dict[str, list[tuple[object, ...]]]:
    snapshot: dict[str, list[tuple[object, ...]]] = {}
    with connection(settings) as conn:
        for table in ORIGIN_TABLES:
            rows = conn.execute(f"SELECT * FROM {table} ORDER BY rowid").fetchall()
            snapshot[table] = [tuple(row) for row in rows]
    return snapshot


def test_delete_by_origin_keeps_shared_fact_and_drops_only_origin_evidence(
    client: TestClient, tmp_settings: Settings
) -> None:
    shared = _ingest(
        client,
        "Deploy uses WAL mode",
        key="s1-shared",
        session_id="session-1",
        artifact_ref="artifact-1",
        excerpt="session one quote one",
    )
    _promote(client, shared)
    _ingest(
        client,
        "Deploy uses WAL mode",
        key="s2-shared",
        session_id="session-2",
        artifact_ref="artifact-2",
        excerpt="session two quote two",
    )
    unique = _ingest(
        client,
        "Unique fact from session one",
        key="s1-unique",
        session_id="session-1",
        artifact_ref="artifact-3",
        excerpt="session one unique excerpt",
    )
    _promote(client, unique)
    other_project = _ingest(
        client,
        "Other project session one fact",
        key="other-project",
        session_id="session-1",
        artifact_ref="artifact-p2",
        excerpt="other project excerpt",
        project_id="proj-2",
    )
    other_session = _ingest(
        client,
        "Unrelated session two fact",
        key="s2-other",
        session_id="session-2",
        artifact_ref="artifact-4",
        excerpt="unrelated session two excerpt",
    )

    response = _origin_delete(client, "session-1")

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["session_id"] == "session-1"
    assert body["tenant_id"] == "default"
    assert body["project_id"] == "proj-1"
    assert body["deleted_memory_ids"] == [unique]
    assert body["kept_memory_ids"] == [shared]
    assert body["removed_evidence"] == 2
    assert body["removed_sources"] == 2
    assert body["audit_event_id"]

    detail = client.get(f"/v1/memory/{shared}", params={"project_id": "proj-1"})
    assert detail.status_code == 200, detail.text
    assert detail.json()["content"] == "Deploy uses WAL mode"
    assert client.get(f"/v1/memory/{unique}", params={"project_id": "proj-1"}).status_code == 404
    other_detail = client.get(f"/v1/memory/{other_project}", params={"project_id": "proj-2"})
    assert other_detail.status_code == 200
    assert (
        client.get(f"/v1/memory/{other_session}", params={"project_id": "proj-1"}).status_code
        == 200
    )

    with connection(tmp_settings) as conn:
        kept_evidence = conn.execute(
            "SELECT source_id, excerpt FROM memory_evidence WHERE memory_id = ?", (shared,)
        ).fetchall()
        kept_sources = conn.execute(
            "SELECT session_id FROM memory_sources WHERE memory_id = ?", (shared,)
        ).fetchall()
        unique_item = conn.execute(
            "SELECT state, current_version_id FROM memory_items WHERE id = ?", (unique,)
        ).fetchone()
        assert unique_item is not None
        assert tuple(unique_item) == ("DELETED", None)
        for table, column in (
            ("memory_versions", "memory_id"),
            ("memory_sources", "memory_id"),
            ("memory_evidence", "memory_id"),
            ("memory_fts", "memory_id"),
        ):
            row = conn.execute(
                f"SELECT COUNT(*) FROM {table} WHERE {column} = ?", (unique,)
            ).fetchone()
            assert row is not None and int(row[0]) == 0, table
        other_rows = conn.execute(
            "SELECT COUNT(*) FROM memory_sources WHERE memory_id = ? AND session_id = 'session-1'",
            (other_project,),
        ).fetchone()
        assert other_rows is not None and int(other_rows[0]) == 1
        all_rows = [tuple(row) for row in conn.execute("SELECT * FROM memory_evidence")]
        assert "session one unique excerpt" not in json.dumps(all_rows)
        all_sources = [tuple(row) for row in conn.execute("SELECT * FROM memory_sources")]
        assert "session one quote one" not in json.dumps(all_sources)
        audits = conn.execute(
            "SELECT actor, action, payload FROM audit_events "
            "WHERE action = 'memory.delete_by_origin'"
        ).fetchall()
    assert [str(row["excerpt"]) for row in kept_evidence] == ["session two quote two"]
    assert [str(row["session_id"]) for row in kept_sources] == ["session-2"]
    assert len(audits) == 1
    assert str(audits[0]["actor"]) == "human-reviewer"
    payload_json = json.loads(str(audits[0]["payload"]))
    assert payload_json["session_id"] == "session-1"
    assert payload_json["reason"] == "remove this session"
    assert payload_json["deleted_memory_ids"] == [unique]
    assert payload_json["kept_memory_ids"] == [shared]
    assert "quote one" not in str(audits[0]["payload"])


def test_delete_by_origin_removes_text_from_proposals_verdicts_and_supersede_rows(
    client: TestClient, tmp_settings: Settings
) -> None:
    quote = "unique quote from session one"
    unique = _ingest(
        client,
        "Unique constraint from session one",
        key="s1-unique",
        session_id="session-1",
        artifact_ref="artifact-1",
        excerpt=quote,
        kind="constraint",
    )
    _promote(client, unique)
    version = _version_id(client, unique)
    verdict_id = _evaluate(client, "Should we keep Unique constraint from session one?")
    before_verdict = client.get(
        f"/v1/advisor/verdicts/{verdict_id}", params={"project_id": "proj-1"}
    )
    assert before_verdict.status_code == 200, before_verdict.text
    assert "Unique constraint from session one" in json.dumps(before_verdict.json())

    quoted = _proposal(
        client,
        [{"op": "create", "content": f"draft mentions {quote}", "excerpt": quote}],
        summary=f"review {quote}",
    )
    assert quoted.status_code == 201, quoted.text
    quoted_id = str(quoted.json()["id"])
    referenced = _proposal(
        client,
        [{"op": "deprecate", "memory_id": unique, "version_id": version, "reason": "cleanup"}],
        summary="referenced proposal",
    )
    assert referenced.status_code == 201, referenced.text
    referenced_id = str(referenced.json()["id"])
    from_session = _proposal(
        client,
        [{"op": "create", "content": "session one draft", "session_id": "session-1"}],
        summary="draft from session one",
    )
    assert from_session.status_code == 201, from_session.text
    from_session_id = str(from_session.json()["id"])

    old_fact = _ingest(
        client,
        "old fact from session one",
        key="s1-old",
        session_id="session-1",
        artifact_ref="artifact-old",
    )
    _promote(client, old_fact)
    superseded = client.post(
        f"/v1/memory/{old_fact}/supersede",
        params={"project_id": "proj-1"},
        json={
            "content": "new fact from session one",
            "kind": "fact",
            "since": "2026-03-01T00:00:00+00:00",
            "reason": "updated",
            "actor": "reviewer",
            "idempotency_key": "sup-session-one",
            "session_id": "session-1",
            "harness": "pi",
            "artifact_ref": "artifact-new",
            "evidence_refs": ["artifact-new"],
            "evidence_type": "artifact",
        },
    )
    assert superseded.status_code == 200, superseded.text
    new_fact = str(superseded.json()["new_memory_id"])

    response = _origin_delete(client, "session-1")

    assert response.status_code == 200, response.text
    body = response.json()
    assert set(body["deleted_memory_ids"]) == {unique, old_fact, new_fact}
    assert body["removed_supersede_rows"] >= 1
    assert body["updated_proposals"] >= 3
    assert body["updated_verdicts"] >= 1
    assert body["removed_verdict_evidence"] >= 1

    after_verdict = client.get(
        f"/v1/advisor/verdicts/{verdict_id}", params={"project_id": "proj-1"}
    )
    assert after_verdict.status_code == 200, after_verdict.text
    assert "Unique constraint from session one" not in json.dumps(after_verdict.json())
    assert "[REDACTED]" in json.dumps(after_verdict.json())

    quoted_body = client.get(f"/v1/memory/proposals/{quoted_id}", params={"project_id": "proj-1"})
    assert quoted_body.status_code == 200, quoted_body.text
    assert quote not in json.dumps(quoted_body.json())
    for proposal_id in (referenced_id, from_session_id):
        fetched = client.get(f"/v1/memory/proposals/{proposal_id}", params={"project_id": "proj-1"})
        assert fetched.status_code == 200, fetched.text
        assert fetched.json()["status"] == "REJECTED"
        assert fetched.json()["operations"] == []

    with connection(tmp_settings) as conn:
        assert (
            int(conn.execute("SELECT COUNT(*) FROM memory_supersede_idempotency").fetchone()[0])
            == 0
        )
        for table, column in (("memory_proposals", "operations"), ("memory_proposals", "summary")):
            rows = conn.execute(f"SELECT {column} FROM {table}").fetchall()
            assert quote not in json.dumps([tuple(row) for row in rows])
        raw_verdict = conn.execute(
            "SELECT question, dictamen FROM advisor_verdicts WHERE id = ?", (verdict_id,)
        ).fetchone()
        assert raw_verdict is not None
        assert "Unique constraint from session one" not in str(raw_verdict["question"])
        assert "Unique constraint from session one" not in str(raw_verdict["dictamen"])
        assert (
            int(
                conn.execute(
                    "SELECT COUNT(*) FROM advisor_verdict_evidence WHERE memory_id = ?",
                    (unique,),
                ).fetchone()[0]
            )
            == 0
        )


def test_delete_by_origin_is_idempotent_and_conflicts_on_reused_key(
    client: TestClient, tmp_settings: Settings
) -> None:
    _ingest(client, "session one fact", key="s1", session_id="session-1", artifact_ref="a1")
    _ingest(client, "session two fact", key="s2", session_id="session-2", artifact_ref="a2")

    first = _origin_delete(client, "session-1", key="origin-idem")
    assert first.status_code == 200, first.text
    after_first = _snapshot(tmp_settings)

    replay = _origin_delete(client, "session-1", key="origin-idem")
    assert replay.status_code == 200, replay.text
    assert replay.json() == first.json()
    assert _snapshot(tmp_settings) == after_first

    conflict = _origin_delete(client, "session-2", key="origin-idem", reason="different")
    assert conflict.status_code == 409, conflict.text
    assert conflict.json() == {"detail": "idempotency key already used for a different request"}
    assert _snapshot(tmp_settings) == after_first


def test_delete_by_origin_rejects_invalid_input_and_unknown_origin_without_side_effects(
    client: TestClient, tmp_settings: Settings
) -> None:
    memory = _ingest(client, "kept fact", key="keep", session_id="session-1", artifact_ref="a1")
    before = _snapshot(tmp_settings)

    missing = client.request(
        "DELETE",
        "/v1/memory/origin/session-1",
        params={"project_id": "proj-1"},
        json={"actor": "reviewer"},
    )
    assert missing.status_code == 422, missing.text
    assert "idempotency_key" in missing.json()["detail"]

    secret = _origin_delete(client, "session-1", reason="leak sk-abcdefghijklmnopqrstuvwx")
    assert secret.status_code == 422, secret.text
    assert "sk-abcdefghijklmnopqrstuvwx" not in secret.text

    foreign_tenant = _origin_delete(client, "session-1", tenant_id="tenant-b")
    assert foreign_tenant.status_code == 403, foreign_tenant.text
    assert foreign_tenant.json() == {"detail": "tenant not allowed"}
    assert _snapshot(tmp_settings) == before

    unknown = _origin_delete(client, "missing-session", key="origin-unknown")
    assert unknown.status_code == 200, unknown.text
    assert unknown.json()["deleted_memory_ids"] == []
    assert unknown.json()["kept_memory_ids"] == []
    assert client.get(f"/v1/memory/{memory}", params={"project_id": "proj-1"}).status_code == 200


def test_delete_by_origin_requires_human_credential_when_configured(
    tmp_path: Path,
) -> None:
    settings = Settings(
        database_path=tmp_path / "origin-auth.db",
        sqlite_busy_timeout_ms=1000,
        allowed_hosts=["127.0.0.1", "localhost", "[::1]", "testserver"],
        api_token=API_TOKEN,
        human_token=HUMAN_TOKEN,
    )
    api_headers = {"Authorization": f"Bearer {API_TOKEN}"}
    human_headers = {**api_headers, "X-Mnemora-Human": HUMAN_TOKEN}
    app = create_app(settings)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        memory = _ingest(
            client,
            "human delete by origin target",
            key="auth-origin",
            session_id="session-1",
            artifact_ref="a1",
            headers=api_headers,
        )
        before = _snapshot(settings)

        without_auth = client.request(
            "DELETE",
            "/v1/memory/origin/session-1",
            params={"project_id": "proj-1"},
            json={"actor": "human", "reason": "cleanup", "idempotency_key": "k-auth"},
        )
        assert without_auth.status_code == 401, without_auth.text
        without_human = _origin_delete(client, "session-1", key="k-auth", headers=api_headers)
        assert without_human.status_code == 403, without_human.text
        assert without_human.json() == {"detail": "human action requires the human credential"}
        wrong_human = _origin_delete(
            client,
            "session-1",
            key="k-auth",
            headers={**api_headers, "X-Mnemora-Human": "wrong-human-token-1234"},
        )
        assert wrong_human.status_code == 403, wrong_human.text
        assert _snapshot(settings) == before
        assert (
            client.get(
                f"/v1/memory/{memory}", params={"project_id": "proj-1"}, headers=api_headers
            ).status_code
            == 200
        )

        allowed = _origin_delete(client, "session-1", key="k-auth", headers=human_headers)
        assert allowed.status_code == 200, allowed.text
        assert allowed.json()["deleted_memory_ids"] == [memory]


def test_single_physical_delete_scrubs_verdicts_and_unreferenced_proposal_quotes(
    client: TestClient, tmp_settings: Settings
) -> None:
    content = "legacy constraint quote text"
    memory = _ingest(
        client,
        content,
        key="legacy",
        session_id="session-1",
        artifact_ref="a1",
        excerpt="legacy excerpt quote",
        kind="constraint",
    )
    _promote(client, memory)
    verdict_id = _evaluate(client, f"Should we keep {content}?")
    proposal = _proposal(
        client,
        [{"op": "create", "content": f"draft quotes {content}", "excerpt": "legacy excerpt quote"}],
        summary=f"review {content}",
    )
    assert proposal.status_code == 201, proposal.text
    proposal_id = str(proposal.json()["id"])

    approval = client.post(
        f"/v1/memory/{memory}/approvals",
        params={"project_id": "proj-1"},
        json={"actor": "approver", "reason": "delete request"},
    )
    assert approval.status_code == 201, approval.text
    deleted = client.request(
        "DELETE",
        f"/v1/memory/{memory}",
        params={"project_id": "proj-1"},
        json={
            "approval_id": approval.json()["approval_id"],
            "idempotency_key": "delete-legacy",
        },
    )
    assert deleted.status_code == 200, deleted.text

    after_verdict = client.get(
        f"/v1/advisor/verdicts/{verdict_id}", params={"project_id": "proj-1"}
    )
    assert after_verdict.status_code == 200, after_verdict.text
    assert content not in json.dumps(after_verdict.json())
    assert "legacy excerpt quote" not in json.dumps(after_verdict.json())
    fetched_proposal = client.get(
        f"/v1/memory/proposals/{proposal_id}", params={"project_id": "proj-1"}
    )
    assert fetched_proposal.status_code == 200, fetched_proposal.text
    assert content not in json.dumps(fetched_proposal.json())
    assert "legacy excerpt quote" not in json.dumps(fetched_proposal.json())


def test_delete_by_origin_keeps_proposal_with_structural_op(client: TestClient) -> None:
    memory = _ingest(client, "create", key="literal-op", session_id="session-1")
    proposal = _proposal(
        client,
        [{"op": "create", "content": "unrelated fact", "kind": "fact"}],
        summary="unrelated proposal",
    )
    assert proposal.status_code == 201, proposal.text
    proposal_id = str(proposal.json()["id"])

    response = _origin_delete(client, "session-1")

    assert response.status_code == 200, response.text
    assert response.json()["deleted_memory_ids"] == [memory]
    kept = client.get(f"/v1/memory/proposals/{proposal_id}", params={"project_id": "proj-1"})
    assert kept.status_code == 200, kept.text
    assert kept.json()["status"] == "PENDING"
    assert kept.json()["operations"][0]["op"] == "create"


def test_delete_by_origin_ignores_null_source_reinforce_evidence(
    client: TestClient,
) -> None:
    memory = _ingest(client, "origin fact", key="o1", session_id="session-1", excerpt="q1")
    reinforced = _proposal(
        client,
        [
            {
                "op": "reinforce",
                "memory_id": memory,
                "version_id": _version_id(client, memory),
                "reason": "more evidence",
                "evidence_ref": "proposal-ref",
                "excerpt": "proposal quote",
            }
        ],
        summary="reinforce origin memory",
    )
    assert reinforced.status_code == 201, reinforced.text
    applied = client.post(
        f"/v1/memory/proposals/{reinforced.json()['id']}/apply",
        params={"project_id": "proj-1"},
        json={"actor": "reviewer", "idempotency_key": "apply-reinforce"},
    )
    assert applied.status_code == 200, applied.text

    response = _origin_delete(client, "session-1")

    assert response.status_code == 200, response.text
    assert response.json()["deleted_memory_ids"] == [memory]
    assert response.json()["kept_memory_ids"] == []
    assert client.get(f"/v1/memory/{memory}", params={"project_id": "proj-1"}).status_code == 404


def test_delete_by_origin_removes_merged_excerpt_from_destination_memory(
    client: TestClient, tmp_settings: Settings
) -> None:
    source = _ingest(client, "src fact", key="m1", session_id="session-1", excerpt="merged quote")
    target = _ingest(client, "dst fact", key="m2", session_id="session-2", artifact_ref="t2")
    merged = _proposal(
        client,
        [
            {
                "op": "merge",
                "memory_id": target,
                "version_id": _version_id(client, target),
                "sources": [{"memory_id": source, "version_id": _version_id(client, source)}],
                "reason": "same fact",
            }
        ],
        summary="merge duplicate",
    )
    assert merged.status_code == 201, merged.text
    applied = client.post(
        f"/v1/memory/proposals/{merged.json()['id']}/apply",
        params={"project_id": "proj-1"},
        json={"actor": "reviewer", "idempotency_key": "apply-merge"},
    )
    assert applied.status_code == 200, applied.text

    response = _origin_delete(client, "session-1")

    assert response.status_code == 200, response.text
    assert response.json()["deleted_memory_ids"] == [source]
    assert client.get(f"/v1/memory/{target}", params={"project_id": "proj-1"}).status_code == 200
    with connection(tmp_settings) as conn:
        rows = conn.execute("SELECT excerpt FROM memory_evidence").fetchall()
    assert "merged quote" not in json.dumps([tuple(row) for row in rows])


def test_delete_by_origin_cannot_delete_another_tenants_origin_memories(
    client: TestClient, tmp_settings: Settings
) -> None:
    default_memory = _ingest(
        client,
        "Default tenant origin fact",
        key="tenant-default",
        session_id="session-1",
        artifact_ref="artifact-default",
    )
    other_content = "Other tenant origin fact"
    with curator(tmp_settings) as service:
        other = service.ingest(
            IngestRequest(
                tenant_id="tenant-b",
                project_id="proj-1",
                memory_type=MemoryType.PROJECT_MEMORY,
                content=other_content,
                content_hash=content_hash(other_content),
                actor="developer",
                session_id="session-1",
                harness="pi",
                event_type="observation",
                confidence=Confidence.HIGH,
                source_type="session",
                artifact_ref="artifact-b",
                evidence_type="artifact",
                evidence_refs=("artifact-b",),
                excerpt="tenant b excerpt",
                observed_at=datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC),
                idempotency_key="tenant-b-ingest",
            )
        )
    other_id = other.memory_id

    response = _origin_delete(client, "session-1", key="origin-tenant-scope")

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["tenant_id"] == "default"
    assert body["deleted_memory_ids"] == [default_memory]
    assert other_id not in body["deleted_memory_ids"]
    assert other_id not in body["kept_memory_ids"]
    with connection(tmp_settings) as conn:
        item = conn.execute(
            "SELECT tenant_id, state, current_version_id FROM memory_items WHERE id = ?",
            (other_id,),
        ).fetchone()
        assert item is not None
        assert item["tenant_id"] == "tenant-b"
        assert item["state"] == "CANDIDATE"
        assert item["current_version_id"] is not None
        for table, column in (
            ("memory_versions", "memory_id"),
            ("memory_sources", "memory_id"),
            ("memory_evidence", "memory_id"),
        ):
            count = conn.execute(
                f"SELECT COUNT(*) FROM {table} WHERE {column} = ?", (other_id,)
            ).fetchone()
            assert count is not None and int(count[0]) >= 1, table
        evidence = conn.execute(
            "SELECT excerpt FROM memory_evidence WHERE memory_id = ?", (other_id,)
        ).fetchone()
        assert evidence is not None and evidence["excerpt"] == "tenant b excerpt"


def test_delete_by_origin_recomputes_verdict_output_hash_after_scrub(
    client: TestClient, tmp_settings: Settings
) -> None:
    content = "unique hash quote from session one"
    memory = _ingest(
        client,
        content,
        key="hash-quote",
        session_id="session-1",
        artifact_ref="artifact-hash",
        kind="constraint",
    )
    _promote(client, memory)
    verdict_id = _evaluate(client, f"Should we keep {content}?")

    before = client.get(f"/v1/advisor/verdicts/{verdict_id}", params={"project_id": "proj-1"})
    assert before.status_code == 200, before.text
    before_body = before.json()
    before_hash = str(before_body["output_hash"])
    before_expected = hashlib.sha256(
        json.dumps(
            before_body["dictamen"],
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
        ).encode("utf-8")
    ).hexdigest()
    assert before_hash == before_expected

    response = _origin_delete(client, "session-1", key="origin-verdict-hash")

    assert response.status_code == 200, response.text
    assert response.json()["updated_verdicts"] >= 1
    after = client.get(f"/v1/advisor/verdicts/{verdict_id}", params={"project_id": "proj-1"})
    assert after.status_code == 200, after.text
    after_body = after.json()
    assert content not in json.dumps(after_body)
    assert "[REDACTED]" in json.dumps(after_body)
    after_expected = hashlib.sha256(
        json.dumps(
            after_body["dictamen"],
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
        ).encode("utf-8")
    ).hexdigest()
    assert after_body["output_hash"] == after_expected
    assert after_body["output_hash"] != before_hash
    with connection(tmp_settings) as conn:
        row = conn.execute(
            "SELECT dictamen, output_hash FROM advisor_verdicts WHERE id = ?",
            (verdict_id,),
        ).fetchone()
        assert row is not None
        stored_expected = hashlib.sha256(
            json.dumps(
                json.loads(str(row["dictamen"])),
                sort_keys=True,
                separators=(",", ":"),
                ensure_ascii=False,
            ).encode("utf-8")
        ).hexdigest()
        assert str(row["output_hash"]) == stored_expected
        assert str(row["output_hash"]) == after_body["output_hash"]
