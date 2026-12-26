"""Acceptance tests for reviewable proposals and the human credential (T12, S5, S12)."""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from memory_api_support import connection, curator, payload
from mnemora import cli
from mnemora.api import create_app
from mnemora.config.settings import Settings
from mnemora.proposals.errors import ProposalConflictError

SECRET = "sk-abcdefghijklmnopqrstuvwx"
API_TOKEN = "fixture-api-token-1234"
HUMAN_TOKEN = "fixture-human-token-1234"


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
    kind: str = "fact",
    topic_key: str | None = None,
    applies_to: list[str] | None = None,
    valid_from: str | None = None,
    headers: dict[str, str] | None = None,
) -> dict[str, Any]:
    body: dict[str, object] = payload(
        content=content,
        idempotency_key=key,
        kind=kind,
    )
    if topic_key is not None:
        body["topic_key"] = topic_key
    if applies_to is not None:
        body["applies_to"] = applies_to
    if valid_from is not None:
        body["valid_from"] = valid_from
    response = client.post("/v1/memory/ingest", json=body, headers=headers)
    assert response.status_code == 201, response.text
    return dict(response.json())


def _promote(client: TestClient, memory_id: str, *, headers: dict[str, str] | None = None) -> None:
    response = client.post(
        f"/v1/memory/{memory_id}/promote",
        params={"project_id": "proj-1"},
        json={
            "actor": "reviewer",
            "reason": "reviewed",
            "idempotency_key": f"promote-{memory_id}",
        },
        headers=headers,
    )
    assert response.status_code == 200, response.text


def _detail(client: TestClient, memory_id: str) -> dict[str, Any]:
    response = client.get(
        f"/v1/memory/{memory_id}",
        params={"project_id": "proj-1"},
    )
    assert response.status_code == 200, response.text
    return dict(response.json())


def _version_id(
    client: TestClient, memory_id: str, *, headers: dict[str, str] | None = None
) -> str:
    response = client.get(
        f"/v1/memory/{memory_id}",
        params={"project_id": "proj-1"},
        headers=headers,
    )
    assert response.status_code == 200, response.text
    return str(response.json()["version_id"])


def _proposal_body(
    *operations: dict[str, object],
    summary: str = "review memory changes",
    actor: str = "agent-1",
    origin: str = "agent",
) -> dict[str, object]:
    return {
        "project_id": "proj-1",
        "origin": origin,
        "summary": summary,
        "actor": actor,
        "operations": list(operations),
    }


def _create_proposal(
    client: TestClient,
    body: dict[str, object],
    *,
    headers: dict[str, str] | None = None,
):
    return client.post("/v1/memory/proposals", json=body, headers=headers)


def _decision(
    client: TestClient,
    proposal_id: str,
    action: str,
    *,
    actor: str = "human-reviewer",
    key: str = "decision-key-1",
    reason: str | None = None,
    headers: dict[str, str] | None = None,
    operations_digest: str | None = None,
):
    body: dict[str, object] = {"actor": actor, "idempotency_key": key}
    if reason is not None:
        body["reason"] = reason
    if operations_digest is not None:
        body["operations_digest"] = operations_digest
    return client.post(
        f"/v1/memory/proposals/{proposal_id}/{action}",
        params={"project_id": "proj-1"},
        json=body,
        headers=headers,
    )


def _audits(settings: Settings) -> list[dict[str, Any]]:
    with connection(settings) as conn:
        rows = conn.execute(
            "SELECT actor, action, subject_type, subject_id, payload FROM audit_events "
            "ORDER BY created_at, id"
        ).fetchall()
    return [
        {
            "actor": str(row["actor"]),
            "action": str(row["action"]),
            "subject_type": str(row["subject_type"]),
            "subject_id": str(row["subject_id"]),
            "payload": json.loads(str(row["payload"])),
        }
        for row in rows
    ]


def _proposal_count(settings: Settings) -> int:
    with connection(settings) as conn:
        row = conn.execute("SELECT COUNT(*) FROM memory_proposals").fetchone()
    assert row is not None
    return int(row[0])


def _memory_state(settings: Settings, memory_id: str) -> str:
    with connection(settings) as conn:
        row = conn.execute("SELECT state FROM memory_items WHERE id = ?", (memory_id,)).fetchone()
    assert row is not None
    return str(row["state"])


def _row_hashes(settings: Settings) -> dict[str, str]:
    """Hash every row of the tables an apply must leave untouched on a refusal."""
    queries = {
        "memory_items": "SELECT * FROM memory_items ORDER BY id",
        "memory_proposal_decisions": "SELECT * FROM memory_proposal_decisions ORDER BY id",
        "audit_events": "SELECT * FROM audit_events ORDER BY id",
        "memory_proposals": "SELECT * FROM memory_proposals ORDER BY id",
    }
    hashes: dict[str, str] = {}
    with connection(settings) as conn:
        for table, query in queries.items():
            digest = hashlib.sha256()
            for row in conn.execute(query).fetchall():
                encoded = json.dumps(
                    list(row), ensure_ascii=False, default=str, separators=(",", ":")
                ).encode("utf-8")
                digest.update(encoded)
                digest.update(b"\n")
            hashes[table] = digest.hexdigest()
    return hashes


def test_create_list_get_apply_atomic_with_supersede_create_and_deprecate(
    client: TestClient, tmp_settings: Settings
) -> None:
    previous = _ingest(
        client,
        "the database is mysql",
        key="db-mysql",
        kind="decision",
        topic_key="database",
    )["memory_id"]
    _promote(client, str(previous))
    previous_version = _version_id(client, str(previous))
    obsolete = _ingest(client, "old deployment note", key="obsolete-note")["memory_id"]
    obsolete_version = _version_id(client, str(obsolete))

    body = _proposal_body(
        {
            "op": "supersede",
            "memory_id": previous,
            "version_id": previous_version,
            "content": "the database is postgresql",
            "kind": "decision",
            "topic_key": "database",
            "since": "2026-03-01T00:00:00+00:00",
            "reason": "migration decided",
        },
        {
            "op": "create",
            "content": "never use mongodb",
            "kind": "constraint",
            "topic_key": "db-policy",
            "applies_to": ["mongodb"],
        },
        {
            "op": "deprecate",
            "memory_id": obsolete,
            "version_id": obsolete_version,
            "reason": "no longer relevant",
        },
    )
    created = _create_proposal(client, body)
    assert created.status_code == 201, created.text
    proposal = created.json()
    proposal_id = str(proposal["id"])
    assert proposal["status"] == "PENDING"
    assert proposal["origin"] == "agent"
    assert proposal["base_versions"] == {
        str(previous): previous_version,
        str(obsolete): obsolete_version,
    }

    listed = client.get(
        "/v1/memory/proposals",
        params={"project_id": "proj-1", "status": "PENDING"},
    )
    assert listed.status_code == 200, listed.text
    assert [item["id"] for item in listed.json()["proposals"]] == [proposal_id]
    filtered = client.get(
        "/v1/memory/proposals",
        params={"project_id": "proj-1", "status": "APPLIED"},
    )
    assert filtered.status_code == 200, filtered.text
    assert filtered.json()["proposals"] == []

    fetched = client.get(f"/v1/memory/proposals/{proposal_id}", params={"project_id": "proj-1"})
    assert fetched.status_code == 200, fetched.text
    assert fetched.json()["id"] == proposal_id

    applied = _decision(client, proposal_id, "apply", key="apply-key-1")
    assert applied.status_code == 200, applied.text
    result = applied.json()
    assert result["proposal"]["status"] == "APPLIED"
    assert result["proposal"]["decided_by"] == "human-reviewer"
    assert result["stale_memory_id"] is None
    assert len(result["changed_memory_ids"]) >= 3

    with connection(tmp_settings) as conn:
        old_row = conn.execute(
            "SELECT valid_to, superseded_by, state FROM memory_items WHERE id = ?",
            (str(previous),),
        ).fetchone()
        new_row = conn.execute(
            "SELECT id, state, valid_from, superseded_by FROM memory_items "
            "WHERE valid_to IS NULL AND content_hash = (SELECT content_hash FROM memory_versions "
            "WHERE content = 'the database is postgresql')"
        ).fetchone()
        obsolete_row = conn.execute(
            "SELECT state FROM memory_items WHERE id = ?", (str(obsolete),)
        ).fetchone()
        created_row = conn.execute(
            "SELECT m.id, m.state, m.kind, m.topic_key, m.applies_to FROM memory_items m "
            "JOIN memory_versions v ON v.id = m.current_version_id "
            "WHERE v.content = 'never use mongodb'"
        ).fetchone()
    assert old_row is not None and old_row["state"] == "ACTIVE"
    assert old_row["valid_to"] is not None
    assert new_row is not None and new_row["state"] == "ACTIVE"
    assert old_row["superseded_by"] == str(new_row["id"])
    assert new_row["superseded_by"] is None
    assert obsolete_row is not None and obsolete_row["state"] == "DEPRECATED"
    assert created_row is not None and created_row["state"] == "CANDIDATE"
    assert created_row["kind"] == "constraint"
    assert created_row["topic_key"] == "db-policy"
    assert json.loads(str(created_row["applies_to"])) == ["mongodb"]

    audits = _audits(tmp_settings)
    proposal_events = [row for row in audits if row["subject_type"] == "memory_proposal"]
    assert [row["action"] for row in proposal_events] == [
        "memory.proposal_created",
        "memory.proposal_applied",
    ]
    assert proposal_events[0]["actor"] == "agent-1"
    assert proposal_events[0]["payload"]["proposal_id"] == proposal_id
    assert proposal_events[0]["payload"]["operations"] == [
        "supersede",
        "create",
        "deprecate",
    ]
    assert proposal_events[1]["actor"] == "human-reviewer"
    assert proposal_events[1]["payload"]["proposal_id"] == proposal_id
    assert proposal_events[1]["payload"]["operations"] == [
        "supersede",
        "create",
        "deprecate",
    ]
    serialized = json.dumps(audits)
    assert "the database is postgresql" not in serialized
    assert "never use mongodb" not in serialized


def test_single_memory_approval_is_promote_proposal(
    client: TestClient, tmp_settings: Settings
) -> None:
    candidate = _ingest(client, "candidate awaiting approval", key="candidate-1")["memory_id"]
    version = _version_id(client, str(candidate))
    created = _create_proposal(
        client,
        _proposal_body(
            {
                "op": "promote",
                "memory_id": candidate,
                "version_id": version,
                "reason": "evidence is sufficient",
            }
        ),
    )
    assert created.status_code == 201, created.text
    proposal_id = str(created.json()["id"])

    applied = _decision(client, proposal_id, "apply", key="approve-single")
    assert applied.status_code == 200, applied.text
    assert _memory_state(tmp_settings, str(candidate)) == "ACTIVE"
    assert applied.json()["changed_memory_ids"] == [str(candidate)]


def test_failing_operation_in_the_middle_rolls_back_everything(
    client: TestClient, tmp_settings: Settings
) -> None:
    previous = _ingest(
        client,
        "the database is mysql",
        key="db-rollback",
        kind="decision",
        topic_key="database",
        valid_from="2026-02-01T00:00:00+00:00",
    )["memory_id"]
    _promote(client, str(previous))
    version = _version_id(client, str(previous))
    created = _create_proposal(
        client,
        _proposal_body(
            {"op": "create", "content": "must not survive rollback"},
            {
                "op": "supersede",
                "memory_id": previous,
                "version_id": version,
                "content": "the database is oracle",
                "kind": "decision",
                "topic_key": "database",
                "since": "2026-01-01T00:00:00+00:00",
                "reason": "invalid since before valid_from",
            },
        ),
    )
    assert created.status_code == 201, created.text
    proposal_id = str(created.json()["id"])
    before_audits = len(_audits(tmp_settings))
    with connection(tmp_settings) as conn:
        before_items = int(conn.execute("SELECT COUNT(*) FROM memory_items").fetchone()[0])

    failed = _decision(client, proposal_id, "apply", key="apply-rollback")
    assert failed.status_code in {409, 422}, failed.text
    assert _proposal_count(tmp_settings) == 1
    fetched = client.get(f"/v1/memory/proposals/{proposal_id}", params={"project_id": "proj-1"})
    assert fetched.status_code == 200
    assert fetched.json()["status"] == "PENDING"
    with connection(tmp_settings) as conn:
        assert int(conn.execute("SELECT COUNT(*) FROM memory_items").fetchone()[0]) == before_items
        assert (
            int(conn.execute("SELECT COUNT(*) FROM memory_proposal_decisions").fetchone()[0]) == 0
        )
        contents = [
            str(row[0]) for row in conn.execute("SELECT content FROM memory_versions").fetchall()
        ]
    assert "must not survive rollback" not in contents
    assert "the database is oracle" not in contents
    assert len(_audits(tmp_settings)) == before_audits


def test_stale_proposal_names_changed_memory_and_applies_nothing(
    client: TestClient, tmp_settings: Settings
) -> None:
    candidate = _ingest(client, "stale candidate", key="stale-1")["memory_id"]
    version = _version_id(client, str(candidate))
    created = _create_proposal(
        client,
        _proposal_body(
            {"op": "create", "content": "must not be created on stale"},
            {
                "op": "promote",
                "memory_id": candidate,
                "version_id": version,
                "reason": "approve",
            },
        ),
    )
    assert created.status_code == 201, created.text
    proposal_id = str(created.json()["id"])
    _promote(client, str(candidate))

    stale = _decision(client, proposal_id, "apply", key="apply-stale")
    assert stale.status_code == 409, stale.text
    assert str(candidate) in stale.json()["detail"]
    fetched = client.get(f"/v1/memory/proposals/{proposal_id}", params={"project_id": "proj-1"})
    assert fetched.json()["status"] == "STALE"
    with connection(tmp_settings) as conn:
        assert (
            int(
                conn.execute(
                    "SELECT COUNT(*) FROM memory_versions WHERE content = ?",
                    ("must not be created on stale",),
                ).fetchone()[0]
            )
            == 0
        )
    actions = [row["action"] for row in _audits(tmp_settings)]
    assert "memory.proposal_stale" in actions

    replay = _decision(client, proposal_id, "apply", key="apply-stale")
    assert replay.status_code == 409, replay.text
    assert str(candidate) in replay.json()["detail"]
    stale_audits = [
        row for row in _audits(tmp_settings) if row["action"] == "memory.proposal_stale"
    ]
    assert len(stale_audits) == 1


def test_two_competing_proposals_first_wins_second_becomes_stale(
    client: TestClient, tmp_settings: Settings
) -> None:
    previous = _ingest(
        client,
        "the database is mysql",
        key="compete-mysql",
        kind="decision",
        topic_key="database",
    )["memory_id"]
    _promote(client, str(previous))
    version = _version_id(client, str(previous))
    first = _create_proposal(
        client,
        _proposal_body(
            {
                "op": "supersede",
                "memory_id": previous,
                "version_id": version,
                "content": "the database is postgresql",
                "kind": "decision",
                "topic_key": "database",
                "since": "2026-03-01T00:00:00+00:00",
                "reason": "first proposal",
            }
        ),
    )
    second = _create_proposal(
        client,
        _proposal_body(
            {
                "op": "supersede",
                "memory_id": previous,
                "version_id": version,
                "content": "the database is sqlite",
                "kind": "decision",
                "topic_key": "database",
                "since": "2026-04-01T00:00:00+00:00",
                "reason": "second proposal",
            }
        ),
    )
    first_id = str(first.json()["id"])
    second_id = str(second.json()["id"])

    applied = _decision(client, first_id, "apply", key="compete-apply-first")
    assert applied.status_code == 200, applied.text
    stale = _decision(client, second_id, "apply", key="compete-apply-second")
    assert stale.status_code == 409, stale.text
    assert str(previous) in stale.json()["detail"]
    fetched = client.get(f"/v1/memory/proposals/{second_id}", params={"project_id": "proj-1"})
    assert fetched.json()["status"] == "STALE"
    with connection(tmp_settings) as conn:
        rows = [
            str(row[0])
            for row in conn.execute(
                "SELECT v.content FROM memory_versions v JOIN memory_items m "
                "ON m.current_version_id = v.id WHERE m.state = 'ACTIVE' "
                "AND m.topic_key = 'database' AND m.valid_to IS NULL"
            ).fetchall()
        ]
    assert rows == ["the database is postgresql"]


def test_idempotent_replays_and_decided_conflicts(
    client: TestClient, tmp_settings: Settings
) -> None:
    candidate = _ingest(client, "idempotent proposal target", key="idem-target")["memory_id"]
    version = _version_id(client, str(candidate))
    created = _create_proposal(
        client,
        _proposal_body(
            {
                "op": "promote",
                "memory_id": candidate,
                "version_id": version,
                "reason": "approve",
            }
        ),
    )
    proposal_id = str(created.json()["id"])
    first = _decision(client, proposal_id, "apply", key="idem-apply")
    assert first.status_code == 200, first.text
    audit_count = len(_audits(tmp_settings))
    with connection(tmp_settings) as conn:
        items_before = int(conn.execute("SELECT COUNT(*) FROM memory_items").fetchone()[0])

    replay = _decision(client, proposal_id, "apply", key="idem-apply")
    assert replay.status_code == 200, replay.text
    assert replay.json() == first.json()
    assert len(_audits(tmp_settings)) == audit_count
    with connection(tmp_settings) as conn:
        assert int(conn.execute("SELECT COUNT(*) FROM memory_items").fetchone()[0]) == items_before

    different_outcome = _decision(client, proposal_id, "reject", key="idem-reject")
    assert different_outcome.status_code == 409, different_outcome.text
    new_key = _decision(client, proposal_id, "apply", key="idem-apply-2")
    assert new_key.status_code == 409, new_key.text

    second_candidate = _ingest(client, "reject idempotent target", key="idem-target-2")["memory_id"]
    second_version = _version_id(client, str(second_candidate))
    rejected_proposal = _create_proposal(
        client,
        _proposal_body(
            {
                "op": "promote",
                "memory_id": second_candidate,
                "version_id": second_version,
                "reason": "approve",
            }
        ),
    )
    rejected_id = str(rejected_proposal.json()["id"])
    rejected = _decision(
        client,
        rejected_id,
        "reject",
        key="idem-reject-2",
        reason="not enough evidence",
    )
    assert rejected.status_code == 200, rejected.text
    assert rejected.json()["proposal"]["status"] == "REJECTED"
    replay_reject = _decision(
        client,
        rejected_id,
        "reject",
        key="idem-reject-2",
        reason="not enough evidence",
    )
    assert replay_reject.status_code == 200, replay_reject.text
    assert replay_reject.json() == rejected.json()
    apply_rejected = _decision(client, rejected_id, "apply", key="idem-apply-rejected")
    assert apply_rejected.status_code == 409, apply_rejected.text
    assert _memory_state(tmp_settings, str(second_candidate)) == "CANDIDATE"
    audits = _audits(tmp_settings)
    reject_audit = [row for row in audits if row["action"] == "memory.proposal_rejected"]
    assert len(reject_audit) == 1
    assert reject_audit[0]["actor"] == "human-reviewer"
    assert reject_audit[0]["payload"]["proposal_id"] == rejected_id
    assert reject_audit[0]["payload"]["operations"] == ["promote"]
    assert reject_audit[0]["payload"]["reason"] == "not enough evidence"


def test_secret_in_summary_operation_or_reject_reason_is_rejected_without_storage(
    client: TestClient, tmp_settings: Settings
) -> None:
    candidate = _ingest(client, "secret filter target", key="secret-target")["memory_id"]
    version = _version_id(client, str(candidate))
    before_audits = len(_audits(tmp_settings))
    cases = [
        _proposal_body(
            {"op": "promote", "memory_id": candidate, "version_id": version, "reason": "ok"},
            summary=f"review with {SECRET}",
        ),
        _proposal_body({"op": "create", "content": f"leaked {SECRET}"}),
        _proposal_body({"op": "create", "content": "safe", "topic_key": SECRET}),
        _proposal_body(
            {"op": "deprecate", "memory_id": candidate, "version_id": version, "reason": SECRET}
        ),
    ]
    for body in cases:
        response = _create_proposal(client, body)
        assert response.status_code == 422, response.text
        assert SECRET not in response.text
    assert _proposal_count(tmp_settings) == 0
    assert len(_audits(tmp_settings)) == before_audits

    created = _create_proposal(
        client,
        _proposal_body(
            {"op": "promote", "memory_id": candidate, "version_id": version, "reason": "ok"}
        ),
    )
    assert created.status_code == 201
    proposal_id = str(created.json()["id"])
    rejected = _decision(client, proposal_id, "reject", reason=f"unsafe {SECRET}", key="secret-r")
    assert rejected.status_code == 422, rejected.text
    assert SECRET not in rejected.text
    fetched = client.get(f"/v1/memory/proposals/{proposal_id}", params={"project_id": "proj-1"})
    assert fetched.json()["status"] == "PENDING"
    assert len(_audits(tmp_settings)) == before_audits + 1


def test_validation_limits_operation_count_and_requires_known_references(
    client: TestClient, tmp_settings: Settings
) -> None:
    operations = [{"op": "create", "content": f"memory {index}"} for index in range(21)]
    too_many = _create_proposal(client, _proposal_body(*operations))
    assert too_many.status_code == 422, too_many.text
    assert _proposal_count(tmp_settings) == 0

    unknown_op = _create_proposal(client, _proposal_body({"op": "delete", "memory_id": "x"}))
    assert unknown_op.status_code == 422, unknown_op.text

    missing = _create_proposal(
        client,
        _proposal_body(
            {
                "op": "promote",
                "memory_id": "missing-memory",
                "version_id": "missing-version",
                "reason": "approve",
            }
        ),
    )
    assert missing.status_code == 404, missing.text
    assert _proposal_count(tmp_settings) == 0


def test_reinforce_and_merge_operations_apply_through_curator(
    client: TestClient, tmp_settings: Settings
) -> None:
    target = _ingest(
        client,
        "shared decision target",
        key="merge-target",
        kind="decision",
        topic_key="merged",
    )["memory_id"]
    _promote(client, str(target))
    duplicate = _ingest(client, "duplicate note", key="merge-source")["memory_id"]
    target_version = _version_id(client, str(target))
    duplicate_version = _version_id(client, str(duplicate))
    created = _create_proposal(
        client,
        _proposal_body(
            {
                "op": "reinforce",
                "memory_id": target,
                "version_id": target_version,
                "reason": "second corroboration",
                "evidence_ref": "artifact-2",
            },
            {
                "op": "merge",
                "memory_id": target,
                "version_id": target_version,
                "sources": [{"memory_id": duplicate, "version_id": duplicate_version}],
                "reason": "same fact",
            },
        ),
    )
    assert created.status_code == 201, created.text
    proposal_id = str(created.json()["id"])
    applied = _decision(client, proposal_id, "apply", key="reinforce-merge")
    assert applied.status_code == 200, applied.text
    assert _memory_state(tmp_settings, str(duplicate)) == "DEPRECATED"
    assert _memory_state(tmp_settings, str(target)) == "ACTIVE"
    with connection(tmp_settings) as conn:
        refs = [
            str(row[0])
            for row in conn.execute(
                "SELECT reference FROM memory_evidence WHERE memory_id = ? ORDER BY reference",
                (str(target),),
            ).fetchall()
        ]
    assert "artifact-2" in refs


def test_physical_delete_purges_text_and_invalidates_referenced_proposals(
    client: TestClient, tmp_settings: Settings
) -> None:
    target_text = "purge this memory text from proposals"
    target = _ingest(client, target_text, key="purge-target")["memory_id"]
    version = _version_id(client, str(target))
    created = _create_proposal(
        client,
        _proposal_body(
            {"op": "deprecate", "memory_id": target, "version_id": version, "reason": "cleanup"},
            summary=f"review {target_text}",
        ),
    )
    assert created.status_code == 201, created.text
    proposal_id = str(created.json()["id"])
    other = _ingest(client, "unrelated memory", key="keep-memory")["memory_id"]
    other_version = _version_id(client, str(other))
    kept = _create_proposal(
        client,
        _proposal_body(
            {
                "op": "promote",
                "memory_id": other,
                "version_id": other_version,
                "reason": "keep",
            }
        ),
    )
    kept_id = str(kept.json()["id"])

    approval = client.post(
        f"/v1/memory/{target}/approvals",
        params={"project_id": "proj-1"},
        json={"actor": "approver", "reason": "delete request"},
    )
    assert approval.status_code == 201, approval.text
    deleted = client.request(
        "DELETE",
        f"/v1/memory/{target}",
        params={"project_id": "proj-1"},
        json={
            "approval_id": approval.json()["approval_id"],
            "idempotency_key": "delete-purge-proposal",
        },
    )
    assert deleted.status_code == 200, deleted.text

    fetched = client.get(f"/v1/memory/proposals/{proposal_id}", params={"project_id": "proj-1"})
    assert fetched.status_code == 200, fetched.text
    body = fetched.json()
    assert body["status"] == "REJECTED"
    assert body["operations"] == []
    assert body["base_versions"] == {}
    assert target_text not in json.dumps(body)
    assert str(target) not in json.dumps(body)
    with connection(tmp_settings) as conn:
        row = conn.execute("SELECT * FROM memory_proposals WHERE id = ?", (proposal_id,)).fetchone()
        assert row is not None
        raw = json.dumps([str(value) for value in tuple(row)])
        assert target_text not in raw
        assert str(target) not in raw
        decisions = int(
            conn.execute(
                "SELECT COUNT(*) FROM memory_proposal_decisions WHERE proposal_id = ?",
                (proposal_id,),
            ).fetchone()[0]
        )
        assert decisions == 0
    kept_fetched = client.get(f"/v1/memory/proposals/{kept_id}", params={"project_id": "proj-1"})
    assert kept_fetched.json()["status"] == "PENDING"


def _auth_headers(*, human: bool = False, api: bool = True) -> dict[str, str]:
    headers: dict[str, str] = {}
    if api:
        headers["Authorization"] = f"Bearer {API_TOKEN}"
    if human:
        headers["X-Mnemora-Human"] = HUMAN_TOKEN
    return headers


def test_proposal_exposes_a_deterministic_operations_digest(
    client: TestClient, tmp_settings: Settings
) -> None:
    candidate = _ingest(client, "digest target", key="digest-target")["memory_id"]
    version = _version_id(client, str(candidate))
    body = _proposal_body(
        {
            "op": "promote",
            "memory_id": candidate,
            "version_id": version,
            "reason": "approve",
        }
    )
    first = _create_proposal(client, body)
    second = _create_proposal(client, body)
    assert first.status_code == 201, first.text
    assert second.status_code == 201, second.text
    first_digest = str(first.json()["operations_digest"])
    assert re.fullmatch(r"[0-9a-f]{64}", first_digest)
    assert second.json()["operations_digest"] == first_digest

    proposal_id = str(first.json()["id"])
    fetched = client.get(f"/v1/memory/proposals/{proposal_id}", params={"project_id": "proj-1"})
    assert fetched.status_code == 200, fetched.text
    assert fetched.json()["operations_digest"] == first_digest
    listed = client.get("/v1/memory/proposals", params={"project_id": "proj-1"})
    assert listed.status_code == 200, listed.text
    listed_digests = {item["id"]: item["operations_digest"] for item in listed.json()["proposals"]}
    assert listed_digests[proposal_id] == first_digest
    assert listed_digests[str(second.json()["id"])] == first_digest

    other = _create_proposal(client, _proposal_body({"op": "create", "content": "another fact"}))
    assert other.status_code == 201, other.text
    assert other.json()["operations_digest"] != first_digest


def test_apply_accepts_the_matching_digest_and_an_omitted_digest(
    client: TestClient, tmp_settings: Settings
) -> None:
    matching = _ingest(client, "matching digest target", key="digest-match")["memory_id"]
    matching_version = _version_id(client, str(matching))
    created = _create_proposal(
        client,
        _proposal_body(
            {
                "op": "promote",
                "memory_id": matching,
                "version_id": matching_version,
                "reason": "approve",
            }
        ),
    )
    assert created.status_code == 201, created.text
    digest = str(created.json()["operations_digest"])
    applied = _decision(
        client,
        str(created.json()["id"]),
        "apply",
        key="digest-match-apply",
        operations_digest=digest,
    )
    assert applied.status_code == 200, applied.text
    assert applied.json()["proposal"]["operations_digest"] == digest
    assert _memory_state(tmp_settings, str(matching)) == "ACTIVE"

    legacy = _ingest(client, "legacy client target", key="digest-legacy")["memory_id"]
    legacy_version = _version_id(client, str(legacy))
    legacy_proposal = _create_proposal(
        client,
        _proposal_body(
            {
                "op": "promote",
                "memory_id": legacy,
                "version_id": legacy_version,
                "reason": "approve",
            }
        ),
    )
    assert legacy_proposal.status_code == 201, legacy_proposal.text
    without_digest = _decision(
        client,
        str(legacy_proposal.json()["id"]),
        "apply",
        key="digest-legacy-apply",
    )
    assert without_digest.status_code == 200, without_digest.text
    assert _memory_state(tmp_settings, str(legacy)) == "ACTIVE"


def test_apply_refuses_a_proposal_changed_since_the_digest_was_shown(
    client: TestClient, tmp_settings: Settings
) -> None:
    deleted = _ingest(client, "obsolete guidance phrase", key="digest-deleted")["memory_id"]
    candidate = _ingest(client, "digest candidate", key="digest-candidate")["memory_id"]
    version = _version_id(client, str(candidate))
    created = _create_proposal(
        client,
        _proposal_body(
            {
                "op": "promote",
                "memory_id": candidate,
                "version_id": version,
                "reason": "obsolete guidance phrase said so",
            }
        ),
    )
    assert created.status_code == 201, created.text
    proposal_id = str(created.json()["id"])
    shown_digest = str(created.json()["operations_digest"])

    approval = client.post(
        f"/v1/memory/{deleted}/approvals",
        params={"project_id": "proj-1"},
        json={"actor": "approver", "reason": "delete request"},
    )
    assert approval.status_code == 201, approval.text
    removed = client.request(
        "DELETE",
        f"/v1/memory/{deleted}",
        params={"project_id": "proj-1"},
        json={
            "approval_id": approval.json()["approval_id"],
            "idempotency_key": "digest-delete",
        },
    )
    assert removed.status_code == 200, removed.text

    fetched = client.get(f"/v1/memory/proposals/{proposal_id}", params={"project_id": "proj-1"})
    assert fetched.status_code == 200, fetched.text
    assert fetched.json()["status"] == "PENDING"
    changed_digest = str(fetched.json()["operations_digest"])
    assert changed_digest != shown_digest
    before_audits = len(_audits(tmp_settings))

    refused = _decision(
        client,
        proposal_id,
        "apply",
        key="digest-stale-apply",
        operations_digest=shown_digest,
    )
    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"] == "proposal changed since the digest was shown"
    still = client.get(f"/v1/memory/proposals/{proposal_id}", params={"project_id": "proj-1"})
    assert still.json()["status"] == "PENDING"
    assert still.json()["operations"] == fetched.json()["operations"]
    assert _memory_state(tmp_settings, str(candidate)) == "CANDIDATE"
    with connection(tmp_settings) as conn:
        decisions = int(
            conn.execute("SELECT COUNT(*) FROM memory_proposal_decisions").fetchone()[0]
        )
    assert decisions == 0
    assert len(_audits(tmp_settings)) == before_audits

    accepted = _decision(
        client,
        proposal_id,
        "apply",
        key="digest-fresh-apply",
        operations_digest=changed_digest,
    )
    assert accepted.status_code == 200, accepted.text
    assert _memory_state(tmp_settings, str(candidate)) == "ACTIVE"


def test_service_apply_refuses_tampered_operations_without_side_effects(
    client: TestClient, tmp_settings: Settings
) -> None:
    candidate = _ingest(client, "tamper target", key="tamper-target")["memory_id"]
    version = _version_id(client, str(candidate))
    created = _create_proposal(
        client,
        _proposal_body(
            {
                "op": "promote",
                "memory_id": candidate,
                "version_id": version,
                "reason": "approve",
            }
        ),
    )
    assert created.status_code == 201, created.text
    proposal_id = str(created.json()["id"])
    fetched = client.get(f"/v1/memory/proposals/{proposal_id}", params={"project_id": "proj-1"})
    assert fetched.status_code == 200, fetched.text
    shown_digest = str(fetched.json()["operations_digest"])

    with connection(tmp_settings) as conn:
        row = conn.execute(
            "SELECT operations FROM memory_proposals WHERE id = ?", (proposal_id,)
        ).fetchone()
        assert row is not None
        operations = json.loads(str(row["operations"]))
        operations[0]["reason"] = "tampered after the digest was shown"
        conn.execute(
            "UPDATE memory_proposals SET operations = ? WHERE id = ?",
            (json.dumps(operations, ensure_ascii=False, separators=(",", ":")), proposal_id),
        )

    before = _row_hashes(tmp_settings)
    with curator(tmp_settings) as service, pytest.raises(ProposalConflictError) as error:
        service.apply_proposal(
            proposal_id,
            tenant_id="default",
            project_id="proj-1",
            actor="human-reviewer",
            idempotency_key="tamper-apply",
            expected_operations_digest=shown_digest,
        )
    assert str(error.value) == "proposal changed since the digest was shown"
    assert _row_hashes(tmp_settings) == before
    assert _memory_state(tmp_settings, str(candidate)) == "CANDIDATE"


def test_agent_api_token_cannot_decide_and_human_credential_can(
    tmp_path: Path, tmp_settings: Settings
) -> None:
    settings = Settings(
        database_path=tmp_path / "auth-proposals.db",
        sqlite_busy_timeout_ms=1000,
        allowed_hosts=["127.0.0.1", "localhost", "[::1]", "testserver"],
        api_token=API_TOKEN,
        human_token=HUMAN_TOKEN,
    )
    app = create_app(settings)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        candidate = _ingest(
            client,
            "human credential target",
            key="auth-target",
            headers=_auth_headers(),
        )["memory_id"]
        version = _version_id(client, str(candidate), headers=_auth_headers())
        created = _create_proposal(
            client,
            _proposal_body(
                {
                    "op": "promote",
                    "memory_id": candidate,
                    "version_id": version,
                    "reason": "approve",
                }
            ),
            headers=_auth_headers(),
        )
        assert created.status_code == 201, created.text
        proposal_id = str(created.json()["id"])

        for missing_headers in (
            _auth_headers(),
            {"Authorization": f"Bearer {API_TOKEN}", "X-Mnemora-Human": "wrong-human-token-1234"},
        ):
            denied = _decision(
                client, proposal_id, "apply", key="agent-apply", headers=missing_headers
            )
            assert denied.status_code == 403, denied.text
            assert denied.json() == {"detail": "human action requires the human credential"}
            pending = client.get(
                f"/v1/memory/proposals/{proposal_id}",
                params={"project_id": "proj-1"},
                headers=_auth_headers(),
            )
            assert pending.json()["status"] == "PENDING"
            assert _memory_state(settings, str(candidate)) == "CANDIDATE"
            with connection(settings) as conn:
                decisions = int(
                    conn.execute(
                        "SELECT COUNT(*) FROM memory_proposal_decisions WHERE proposal_id = ?",
                        (proposal_id,),
                    ).fetchone()[0]
                )
            assert decisions == 0

        for action, payload_body in (
            ("promote", {"actor": "agent", "reason": "r", "idempotency_key": "k1"}),
            ("mark-uncertain", {"actor": "agent", "reason": "r", "idempotency_key": "k2"}),
            ("deprecate", {"actor": "agent", "reason": "r", "idempotency_key": "k3"}),
            ("approvals", {"actor": "agent", "reason": "r"}),
        ):
            denied_route = client.post(
                f"/v1/memory/{candidate}/{action}",
                params={"project_id": "proj-1"},
                json=payload_body,
                headers=_auth_headers(),
            )
            assert denied_route.status_code == 403, (action, denied_route.text)
            assert denied_route.json() == {"detail": "human action requires the human credential"}
            assert _memory_state(settings, str(candidate)) == "CANDIDATE"
        with connection(settings) as conn:
            audits = int(
                conn.execute(
                    "SELECT COUNT(*) FROM audit_events WHERE subject_id = ?",
                    (candidate,),
                ).fetchone()[0]
            )
            approvals = int(
                conn.execute(
                    "SELECT COUNT(*) FROM memory_approvals WHERE memory_id = ?",
                    (candidate,),
                ).fetchone()[0]
            )
        assert audits == 0
        assert approvals == 0

        approved = _decision(
            client,
            proposal_id,
            "apply",
            key="human-apply",
            headers=_auth_headers(human=True),
        )
        assert approved.status_code == 200, approved.text
        assert _memory_state(settings, str(candidate)) == "ACTIVE"

        second = _ingest(
            client, "human reject target", key="auth-target-2", headers=_auth_headers()
        )["memory_id"]
        second_version = _version_id(client, str(second), headers=_auth_headers())
        rejected_proposal = _create_proposal(
            client,
            _proposal_body(
                {
                    "op": "promote",
                    "memory_id": second,
                    "version_id": second_version,
                    "reason": "approve",
                }
            ),
            headers=_auth_headers(),
        )
        rejected_id = str(rejected_proposal.json()["id"])
        denied_reject = _decision(
            client, rejected_id, "reject", key="agent-reject", headers=_auth_headers()
        )
        assert denied_reject.status_code == 403
        assert denied_reject.json() == {"detail": "human action requires the human credential"}
        rejected_pending = client.get(
            f"/v1/memory/proposals/{rejected_id}",
            params={"project_id": "proj-1"},
            headers=_auth_headers(),
        )
        assert rejected_pending.json()["status"] == "PENDING"
        human_reject = _decision(
            client,
            rejected_id,
            "reject",
            key="human-reject",
            headers=_auth_headers(human=True),
        )
        assert human_reject.status_code == 200, human_reject.text

        delete_target = _ingest(
            client, "human delete target", key="auth-target-3", headers=_auth_headers()
        )["memory_id"]
        denied_approval = client.post(
            f"/v1/memory/{delete_target}/approvals",
            params={"project_id": "proj-1"},
            json={"actor": "agent", "reason": "delete request"},
            headers=_auth_headers(),
        )
        assert denied_approval.status_code == 403
        assert denied_approval.json() == {"detail": "human action requires the human credential"}
        human_approval = client.post(
            f"/v1/memory/{delete_target}/approvals",
            params={"project_id": "proj-1"},
            json={"actor": "human-reviewer", "reason": "delete request"},
            headers=_auth_headers(human=True),
        )
        assert human_approval.status_code == 201, human_approval.text
        denied_delete = client.request(
            "DELETE",
            f"/v1/memory/{delete_target}",
            params={"project_id": "proj-1"},
            json={
                "approval_id": human_approval.json()["approval_id"],
                "idempotency_key": "agent-delete",
            },
            headers=_auth_headers(),
        )
        assert denied_delete.status_code == 403
        assert denied_delete.json() == {"detail": "human action requires the human credential"}
        assert _memory_state(settings, str(delete_target)) == "CANDIDATE"
        human_delete = client.request(
            "DELETE",
            f"/v1/memory/{delete_target}",
            params={"project_id": "proj-1"},
            json={
                "approval_id": human_approval.json()["approval_id"],
                "idempotency_key": "human-delete",
            },
            headers=_auth_headers(human=True),
        )
        assert human_delete.status_code == 200, human_delete.text
        assert _memory_state(settings, str(delete_target)) == "DELETED"


def test_without_human_token_api_token_suffices_and_ready_warns(tmp_path: Path) -> None:
    settings = Settings(
        database_path=tmp_path / "old-install.db",
        sqlite_busy_timeout_ms=1000,
        allowed_hosts=["127.0.0.1", "localhost", "[::1]", "testserver"],
        api_token=API_TOKEN,
    )
    app = create_app(settings)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        ready = client.get("/ready")
        assert ready.status_code == 200, ready.text
        assert ready.json()["human_credential"] == "not configured"
        candidate = _ingest(client, "legacy install memory", key="legacy", headers=_auth_headers())[
            "memory_id"
        ]
        _promote(client, str(candidate), headers=_auth_headers())
        assert _memory_state(settings, str(candidate)) == "ACTIVE"

    configured = Settings(
        database_path=tmp_path / "configured.db",
        sqlite_busy_timeout_ms=1000,
        allowed_hosts=["127.0.0.1", "localhost", "[::1]", "testserver"],
        api_token=API_TOKEN,
        human_token=HUMAN_TOKEN,
    )
    app = create_app(configured)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        ready = client.get("/ready")
        assert ready.status_code == 200, ready.text
        assert ready.json()["human_credential"] is None


def test_setup_creates_human_token_0600_never_printed_and_settings_load_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import io

    monkeypatch.delenv("MNEMORA_API_TOKEN", raising=False)
    monkeypatch.delenv("MNEMORA_HUMAN_TOKEN", raising=False)
    data_dir = tmp_path / "data"
    out, err = io.StringIO(), io.StringIO()
    code = cli.main(
        ["setup", "pi"],
        stdout=out,
        stderr=err,
        which=lambda _name: "/usr/bin/pi",
        run_command=lambda _argv: 0,
        settings_path=tmp_path / "settings.json",
        data_dir=data_dir,
    )
    assert code == 0
    human_path = data_dir / "human-token"
    api_path = data_dir / "api-token"
    assert human_path.is_file()
    assert api_path.is_file()
    assert human_path.stat().st_mode & 0o777 == 0o600
    assert api_path.stat().st_mode & 0o777 == 0o600
    human = human_path.read_text(encoding="utf-8").strip()
    api = api_path.read_text(encoding="utf-8").strip()
    assert len(human) >= 16
    assert human != api
    combined = out.getvalue() + err.getvalue()
    assert human not in combined
    assert api not in combined
    settings = Settings(database_path=data_dir / "mnemora.db", sqlite_busy_timeout_ms=1000)
    assert settings.human_token == human
    assert settings.api_token == api


def test_human_credential_uses_constant_time_comparison(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import hmac

    settings = Settings(
        database_path=tmp_path / "constant-human.db",
        sqlite_busy_timeout_ms=1000,
        allowed_hosts=["127.0.0.1", "localhost", "[::1]", "testserver"],
        api_token=API_TOKEN,
        human_token=HUMAN_TOKEN,
    )
    calls: list[tuple[bytes | str, bytes | str]] = []
    real_compare = hmac.compare_digest

    def spy(left: bytes | str, right: bytes | str) -> bool:
        calls.append((left, right))
        return real_compare(left, right)

    monkeypatch.setattr("mnemora.api.auth.hmac.compare_digest", spy)
    app = create_app(settings)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        candidate = _ingest(
            client, "constant time target", key="constant-time", headers=_auth_headers()
        )["memory_id"]
        denied = client.post(
            f"/v1/memory/{candidate}/promote",
            params={"project_id": "proj-1"},
            json={"actor": "agent", "reason": "r", "idempotency_key": "ct-1"},
            headers={
                "Authorization": f"Bearer {API_TOKEN}",
                "X-Mnemora-Human": "wrong-h-token-1234",
            },
        )
        assert denied.status_code == 403
        calls.clear()
        allowed = client.post(
            f"/v1/memory/{candidate}/promote",
            params={"project_id": "proj-1"},
            json={"actor": "human-reviewer", "reason": "r", "idempotency_key": "ct-2"},
            headers=_auth_headers(human=True),
        )
        assert allowed.status_code == 200, allowed.text
    assert (HUMAN_TOKEN.encode(), HUMAN_TOKEN.encode()) in calls


def test_human_token_settings_validate_env_and_load_local_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("MNEMORA_HUMAN_TOKEN", raising=False)
    monkeypatch.delenv("MNEMORA_API_TOKEN", raising=False)
    blank_message = (
        "MNEMORA_HUMAN_TOKEN is set but empty; unset it to run without authentication "
        "or provide a token of at least 16 characters"
    )
    for value in ("", "   ", "\t\n "):
        monkeypatch.setenv("MNEMORA_HUMAN_TOKEN", value)
        with pytest.raises(ValidationError) as error:
            Settings(database_path=tmp_path / "blank.db")
        assert blank_message in str(error.value)
    monkeypatch.setenv("MNEMORA_HUMAN_TOKEN", "fifteen-chars!!")
    with pytest.raises(ValidationError) as short_error:
        Settings(database_path=tmp_path / "short.db")
    assert "MNEMORA_HUMAN_TOKEN must be at least 16 characters" in str(short_error.value)
    monkeypatch.setenv("MNEMORA_HUMAN_TOKEN", "human token with spaces")
    with pytest.raises(ValidationError) as space_error:
        Settings(database_path=tmp_path / "space.db")
    assert "MNEMORA_HUMAN_TOKEN must not contain whitespace or control characters" in str(
        space_error.value
    )
    monkeypatch.setenv("MNEMORA_HUMAN_TOKEN", HUMAN_TOKEN)
    from_env = Settings(database_path=tmp_path / "env.db")
    assert from_env.human_token == HUMAN_TOKEN
    monkeypatch.delenv("MNEMORA_HUMAN_TOKEN", raising=False)
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    (data_dir / "human-token").write_text(f"{HUMAN_TOKEN}\n", encoding="utf-8")
    (data_dir / "api-token").write_text(f"{API_TOKEN}\n", encoding="utf-8")
    from_file = Settings(database_path=data_dir / "mnemora.db", sqlite_busy_timeout_ms=1000)
    assert from_file.human_token == HUMAN_TOKEN
    assert from_file.api_token == API_TOKEN


@pytest.mark.parametrize("status", ["AUTO_APPLIED", "VETOED", "REVERTED"])
def test_widened_proposal_status_does_not_break_the_proposal_api_route(
    tmp_settings: Settings, status: str
) -> None:
    app = create_app(tmp_settings)
    with TestClient(app, base_url="http://127.0.0.1", raise_server_exceptions=False) as client:
        with connection(tmp_settings) as conn:
            conn.execute(
                """
                INSERT INTO memory_proposals (
                    id, tenant_id, project_id, origin, status, summary, operations,
                    base_versions, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    "prop-widened",
                    "default",
                    "proj-1",
                    "agent",
                    status,
                    "widened status",
                    json.dumps([{"op": "create", "content": "new fact"}]),
                    "{}",
                    "2026-01-01T00:00:00+00:00",
                ),
            )
        response = client.get("/v1/memory/proposals/prop-widened", params={"project_id": "proj-1"})

    assert response.status_code == 200, response.text
    assert response.json()["status"] == status
    assert response.json()["tier"] == 3
