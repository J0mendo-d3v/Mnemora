"""Acceptance tests for reviewable proposals (T12, S5, S12)."""

from __future__ import annotations

import json
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient

from memory_api_support import connection, payload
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
    content: str,
    *,
    key: str,
    kind: str = "fact",
    topic_key: str | None = None,
    applies_to: list[str] | None = None,
    valid_from: str | None = None,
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
    response = client.post("/v1/memory/ingest", json=body)
    assert response.status_code == 201, response.text
    return dict(response.json())


def _promote(client: TestClient, memory_id: str) -> None:
    response = client.post(
        f"/v1/memory/{memory_id}/promote",
        params={"project_id": "proj-1"},
        json={
            "actor": "reviewer",
            "reason": "reviewed",
            "idempotency_key": f"promote-{memory_id}",
        },
    )
    assert response.status_code == 200, response.text


def _detail(client: TestClient, memory_id: str) -> dict[str, Any]:
    response = client.get(
        f"/v1/memory/{memory_id}",
        params={"project_id": "proj-1"},
    )
    assert response.status_code == 200, response.text
    return dict(response.json())


def _version_id(client: TestClient, memory_id: str) -> str:
    response = client.get(
        f"/v1/memory/{memory_id}",
        params={"project_id": "proj-1"},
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
):
    return client.post("/v1/memory/proposals", json=body)


def _decision(
    client: TestClient,
    proposal_id: str,
    action: str,
    *,
    actor: str = "human-reviewer",
    key: str = "decision-key-1",
    reason: str | None = None,
):
    body: dict[str, object] = {"actor": actor, "idempotency_key": key}
    if reason is not None:
        body["reason"] = reason
    return client.post(
        f"/v1/memory/proposals/{proposal_id}/{action}",
        params={"project_id": "proj-1"},
        json=body,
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
