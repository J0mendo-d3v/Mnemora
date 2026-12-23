"""Tests for deterministic proposal tiering and Tier 2 auto-apply (T20b, S16)."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from memory_api_support import connection
from mnemora.api import create_app
from mnemora.config.settings import Settings
from mnemora.config.tiering import Tier2AutoApplyConfig
from mnemora.curator.service import (
    TIER2_SYSTEM_ACTOR,
    CuratorService,
    tier2_auto_apply_key,
)
from mnemora.infra.sqlite.connection import connect
from mnemora.infra.sqlite.memory_uow import SqliteMemoryUnitOfWork
from mnemora.infra.sqlite.migrations import apply_migrations
from mnemora.ingestion.gateway import IngestionGateway
from mnemora.ingestion.observation import Observation
from mnemora.memory.enums import (
    Confidence,
    IngestionChannel,
    MemoryKind,
    MemoryType,
    SourceTrust,
)
from mnemora.proposals.enums import (
    ProposalAutomationStatus,
    ProposalOrigin,
    ProposalStatus,
    ProposalTier,
)
from mnemora.proposals.errors import ProposalConflictError, ProposalNotFoundError
from mnemora.proposals.models import (
    CreateOperation,
    PromoteOperation,
    ReinforceOperation,
    SupersedeOperation,
)
from mnemora.proposals.tiering import (
    TierEvidence,
    TierMemory,
    classify_proposal_tier,
)

NOW = datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)
API_TOKEN = "fixture-api-token-1234"


@pytest.fixture
def db(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    connection = connect(tmp_path / "tiering.db", busy_timeout_ms=1000)
    apply_migrations(connection)
    try:
        yield connection
    finally:
        connection.close()


def _evidence(
    trust: SourceTrust | str | None = SourceTrust.USER,
    *,
    origin: str | None = "session-1",
    memory_id: str = "memory-1",
) -> TierEvidence:
    return TierEvidence(memory_id=memory_id, source_trust=trust, origin=origin)


def _memory(
    *,
    memory_id: str = "memory-1",
    kind: MemoryKind | str | None = MemoryKind.FACT,
    trust: SourceTrust | str | None = SourceTrust.USER,
) -> TierMemory:
    return TierMemory(memory_id=memory_id, kind=kind, source_trust=trust)


def _reinforce_ops(*memory_ids: str) -> list[dict[str, object]]:
    return [{"op": "reinforce", "memory_id": memory_id} for memory_id in memory_ids]


def _observation(
    content: str,
    *,
    key: str = "key-1",
    session_id: str = "session-1",
    tenant_id: str = "default",
    project_id: str = "proj-1",
    memory_type: MemoryType = MemoryType.PROJECT_MEMORY,
    kind: MemoryKind = MemoryKind.FACT,
    topic_key: str | None = None,
) -> Observation:
    return Observation(
        tenant_id=tenant_id,
        project_id=project_id,
        memory_type=memory_type,
        content=content,
        actor="developer",
        session_id=session_id,
        harness="pi",
        timestamp=NOW,
        event_type="observation",
        confidence=Confidence.HIGH,
        source_type="session",
        artifact_ref=f"artifact-{session_id}",
        evidence_refs=(f"artifact-{session_id}",),
        evidence_type="artifact",
        idempotency_key=key,
        kind=kind,
        topic_key=topic_key,
    )


def _ingest(
    curator: CuratorService,
    content: str,
    *,
    key: str = "key-1",
    session_id: str = "session-1",
    channel: IngestionChannel = IngestionChannel.AGENT_ADAPTER,
    tenant_id: str = "default",
    project_id: str = "proj-1",
    memory_type: MemoryType = MemoryType.PROJECT_MEMORY,
    kind: MemoryKind = MemoryKind.FACT,
    topic_key: str | None = None,
) -> str:
    result = IngestionGateway(curator).ingest(
        _observation(
            content,
            key=key,
            session_id=session_id,
            tenant_id=tenant_id,
            project_id=project_id,
            memory_type=memory_type,
            kind=kind,
            topic_key=topic_key,
        ),
        channel=channel,
    )
    return result.memory_id


def _version_id(connection: sqlite3.Connection, memory_id: str) -> str:
    row = connection.execute(
        "SELECT current_version_id FROM memory_items WHERE id = ?", (memory_id,)
    ).fetchone()
    assert row is not None and row[0] is not None
    return str(row[0])


def _reinforce_proposal(
    curator: CuratorService,
    connection: sqlite3.Connection,
    memory_id: str,
    *,
    tenant_id: str = "default",
    project_id: str = "proj-1",
    reason: str = "additional corroboration",
    evidence_ref: str = "artifact-extra",
):
    return curator.create_proposal(
        tenant_id=tenant_id,
        project_id=project_id,
        origin=ProposalOrigin.AGENT,
        summary="reinforce memory",
        actor="agent-1",
        operations=(
            ReinforceOperation(
                op="reinforce",
                memory_id=memory_id,
                version_id=_version_id(connection, memory_id),
                reason=reason,
                evidence_ref=evidence_ref,
            ),
        ),
    )


def _count(connection: sqlite3.Connection, table: str, *, where: str = "") -> int:
    row = connection.execute(f"SELECT COUNT(*) FROM {table} {where}").fetchone()
    assert row is not None
    return int(row[0])


def _audits(connection: sqlite3.Connection) -> list[dict[str, Any]]:
    rows = connection.execute(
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


# Pure classifier table tests (S16).


@pytest.mark.parametrize(
    "op_name",
    ["create", "supersede", "promote", "deprecate", "merge", "delete", "update", ""],
)
@pytest.mark.parametrize(
    "trust_mix",
    [
        (SourceTrust.USER,),
        (SourceTrust.AGENT,),
        (SourceTrust.USER, SourceTrust.AGENT),
        (SourceTrust.UNTRUSTED,),
        (SourceTrust.USER, SourceTrust.UNTRUSTED),
    ],
)
def test_classifier_non_reinforce_and_unknown_operations_are_always_tier_3(
    op_name: str,
    trust_mix: tuple[SourceTrust, ...],
) -> None:
    operations: list[object] = [{"op": op_name, "memory_id": "memory-1"}]
    evidence = [
        _evidence(trust, origin=f"session-{index}") for index, trust in enumerate(trust_mix)
    ]

    tier = classify_proposal_tier(
        operations,
        evidence=evidence,
        memories={"memory-1": _memory()},
    )

    assert tier is ProposalTier.TIER_3


@pytest.mark.parametrize(
    ("trusts", "expected"),
    [
        ((SourceTrust.USER,), ProposalTier.TIER_2),
        ((SourceTrust.AGENT,), ProposalTier.TIER_2),
        ((SourceTrust.USER, SourceTrust.AGENT), ProposalTier.TIER_2),
        ((SourceTrust.UNTRUSTED,), ProposalTier.TIER_3),
        ((SourceTrust.USER, SourceTrust.UNTRUSTED), ProposalTier.TIER_3),
        ((SourceTrust.AGENT, SourceTrust.UNTRUSTED), ProposalTier.TIER_3),
        ((None,), ProposalTier.TIER_3),
        (("UNTRUSTED",), ProposalTier.TIER_3),
        (("ROOT",), ProposalTier.TIER_3),
        ((), ProposalTier.TIER_3),
    ],
)
def test_classifier_reinforce_trust_mix_table(
    trusts: tuple[SourceTrust | str | None, ...],
    expected: ProposalTier,
) -> None:
    evidence = [_evidence(trust, origin=f"session-{index}") for index, trust in enumerate(trusts)]

    tier = classify_proposal_tier(
        _reinforce_ops("memory-1"),
        evidence=evidence,
        memories={"memory-1": _memory()},
    )

    assert tier is expected


@pytest.mark.parametrize(
    ("memories", "evidence", "expected"),
    [
        ({}, [_evidence()], ProposalTier.TIER_3),
        ({"memory-1": _memory()}, [], ProposalTier.TIER_3),
        ({"memory-1": _memory()}, [_evidence(memory_id="memory-2")], ProposalTier.TIER_3),
        (
            {"memory-1": _memory(trust=SourceTrust.UNTRUSTED)},
            [_evidence()],
            ProposalTier.TIER_3,
        ),
        (
            {"memory-1": _memory(trust=None)},
            [_evidence()],
            ProposalTier.TIER_3,
        ),
        (
            {"memory-1": _memory(kind="unknown-kind")},
            [_evidence()],
            ProposalTier.TIER_3,
        ),
        (
            {"memory-1": _memory(kind=None)},
            [_evidence()],
            ProposalTier.TIER_3,
        ),
    ],
)
def test_classifier_missing_or_legacy_memory_evidence_fails_closed(
    memories: dict[str, TierMemory],
    evidence: list[TierEvidence],
    expected: ProposalTier,
) -> None:
    tier = classify_proposal_tier(_reinforce_ops("memory-1"), evidence=evidence, memories=memories)

    assert tier is expected


def test_classifier_multi_operation_mix_fails_closed() -> None:
    operations: list[object] = [
        {"op": "reinforce", "memory_id": "memory-1"},
        {"op": "create"},
    ]

    tier = classify_proposal_tier(
        operations,
        evidence=[_evidence()],
        memories={"memory-1": _memory()},
    )

    assert tier is ProposalTier.TIER_3


def test_classifier_unknown_error_fails_closed() -> None:
    assert (
        classify_proposal_tier(
            object(),  # type: ignore[arg-type]
            evidence=[_evidence()],
            memories={"memory-1": _memory()},
        )
        is ProposalTier.TIER_3
    )


@pytest.mark.parametrize("kind", [MemoryKind.DECISION, MemoryKind.PREFERENCE])
def test_classifier_decision_and_preference_require_multiple_origins(
    kind: MemoryKind,
) -> None:
    evidence_single = [_evidence(origin="session-1")]
    evidence_same_origin = [
        _evidence(origin="session-1"),
        _evidence(origin="session-1"),
    ]
    evidence_unknown_origin = [
        _evidence(origin=None),
        _evidence(origin=None),
    ]
    evidence_multi = [
        _evidence(origin="session-1"),
        _evidence(origin="session-2"),
    ]
    memories = {"memory-1": _memory(kind=kind)}

    assert (
        classify_proposal_tier(
            _reinforce_ops("memory-1"), evidence=evidence_single, memories=memories
        )
        is ProposalTier.TIER_3
    )
    assert (
        classify_proposal_tier(
            _reinforce_ops("memory-1"), evidence=evidence_same_origin, memories=memories
        )
        is ProposalTier.TIER_3
    )
    assert (
        classify_proposal_tier(
            _reinforce_ops("memory-1"), evidence=evidence_unknown_origin, memories=memories
        )
        is ProposalTier.TIER_3
    )
    assert (
        classify_proposal_tier(
            _reinforce_ops("memory-1"), evidence=evidence_multi, memories=memories
        )
        is ProposalTier.TIER_2
    )


def test_classifier_fact_single_origin_and_untrusted_decision_multi_origin() -> None:
    assert (
        classify_proposal_tier(
            _reinforce_ops("memory-1"),
            evidence=[_evidence(origin="session-1")],
            memories={"memory-1": _memory(kind=MemoryKind.FACT)},
        )
        is ProposalTier.TIER_2
    )
    assert (
        classify_proposal_tier(
            _reinforce_ops("memory-1"),
            evidence=[
                _evidence(origin="session-1"),
                _evidence(SourceTrust.UNTRUSTED, origin="session-2"),
            ],
            memories={"memory-1": _memory(kind=MemoryKind.DECISION)},
        )
        is ProposalTier.TIER_3
    )


# Service-level auto-apply tests.


def test_tier2_config_is_disabled_by_default() -> None:
    config = Tier2AutoApplyConfig()

    assert config.enabled_for("default", "proj-1") is False


def test_auto_apply_disabled_by_default_keeps_tier_2_pending(db: sqlite3.Connection) -> None:
    curator = CuratorService(SqliteMemoryUnitOfWork(db))
    memory_id = _ingest(curator, "trusted fact")
    curator.promote(memory_id, actor="reviewer")

    proposal = _reinforce_proposal(curator, db, memory_id)

    assert proposal.tier is ProposalTier.TIER_2
    assert proposal.status is ProposalStatus.PENDING
    assert _count(db, "memory_proposal_inverses") == 0
    assert _count(db, "memory_proposal_decisions") == 0
    assert [row["action"] for row in _audits(db)] == ["memory.proposal_created"]
    assert _count(db, "memory_events", where="WHERE event_type = 'MEMORY_REINFORCED'") == 0


def test_enabled_auto_apply_applies_tier_2_with_system_actor_audit_and_inverses(
    db: sqlite3.Connection,
) -> None:
    curator = CuratorService(
        SqliteMemoryUnitOfWork(db),
        tier2_config=Tier2AutoApplyConfig.from_pairs([("default", "proj-1")]),
    )
    memory_id = _ingest(curator, "trusted fact to reinforce")
    curator.promote(memory_id, actor="reviewer")
    before_evidence_ids = [
        str(row[0])
        for row in db.execute(
            "SELECT id FROM memory_evidence WHERE memory_id = ? ORDER BY id", (memory_id,)
        ).fetchall()
    ]

    proposal = _reinforce_proposal(curator, db, memory_id, evidence_ref="artifact-extra")

    assert proposal.tier is ProposalTier.TIER_2
    assert proposal.status is ProposalAutomationStatus.AUTO_APPLIED
    assert proposal.decided_by == TIER2_SYSTEM_ACTOR
    assert proposal.decided_at is not None

    inverse = db.execute(
        "SELECT tenant_id, project_id, proposal_id, operation_index, operation_name, "
        "memory_id, before_snapshot, created_at FROM memory_proposal_inverses"
    ).fetchall()
    assert len(inverse) == 1
    row = inverse[0]
    assert tuple(row[:6]) == (
        "default",
        "proj-1",
        proposal.id,
        0,
        "reinforce",
        memory_id,
    )
    snapshot = json.loads(str(row["before_snapshot"]))
    assert snapshot["state"] == "ACTIVE"
    assert snapshot["memory_id"] == memory_id
    assert snapshot["evidence_ids"] == before_evidence_ids
    assert row["created_at"]

    decision_rows = db.execute(
        "SELECT action, idempotency_key, status, actor, result_json FROM memory_proposal_decisions"
    ).fetchall()
    assert len(decision_rows) == 1
    decision = decision_rows[0]
    assert decision["action"] == "apply"
    assert decision["idempotency_key"] == tier2_auto_apply_key("default", "proj-1", proposal.id)
    assert decision["status"] == "APPLIED"
    assert decision["actor"] == TIER2_SYSTEM_ACTOR
    result_json = json.loads(str(decision["result_json"]))
    assert result_json["proposal"]["status"] == "AUTO_APPLIED"

    audits = _audits(db)
    auto_audits = [item for item in audits if item["action"] == "memory.proposal_auto_applied"]
    assert len(auto_audits) == 1
    auto_audit = auto_audits[0]
    assert auto_audit["actor"] == TIER2_SYSTEM_ACTOR
    assert auto_audit["subject_type"] == "memory_proposal"
    assert auto_audit["subject_id"] == proposal.id
    assert auto_audit["payload"]["proposal_id"] == proposal.id
    assert auto_audit["payload"]["operations"] == ["reinforce"]
    assert auto_audit["payload"]["changed_memory_ids"] == [memory_id]
    assert auto_audit["payload"]["tier"] == 2

    reinforced_events = db.execute(
        "SELECT actor, evidence_refs FROM memory_events "
        "WHERE memory_id = ? AND event_type = 'MEMORY_REINFORCED'",
        (memory_id,),
    ).fetchall()
    assert len(reinforced_events) == 1
    assert str(reinforced_events[0]["actor"]) == TIER2_SYSTEM_ACTOR
    evidence_refs = [
        str(row[0])
        for row in db.execute(
            "SELECT reference FROM memory_evidence WHERE memory_id = ? ORDER BY reference",
            (memory_id,),
        ).fetchall()
    ]
    assert "artifact-extra" in evidence_refs


def test_tier_2_with_one_untrusted_evidence_stays_pending(db: sqlite3.Connection) -> None:
    curator = CuratorService(
        SqliteMemoryUnitOfWork(db),
        tier2_config=Tier2AutoApplyConfig.from_pairs([("default", "proj-1")]),
    )
    memory_id = _ingest(curator, "trusted fact with one bad source", key="k1")
    _ingest(
        curator,
        "trusted fact with one bad source",
        key="k2",
        session_id="session-untrusted",
        channel=IngestionChannel.TOOL_OUTPUT,
    )

    proposal = _reinforce_proposal(curator, db, memory_id)

    assert proposal.tier is ProposalTier.TIER_3
    assert proposal.status is ProposalStatus.PENDING
    assert _count(db, "memory_proposal_inverses") == 0
    assert _count(db, "memory_proposal_decisions") == 0
    assert all(row["action"] != "memory.proposal_auto_applied" for row in _audits(db))
    assert _count(db, "memory_events", where="WHERE event_type = 'MEMORY_REINFORCED'") == 0


def test_tier_3_stays_pending_when_enabled(db: sqlite3.Connection) -> None:
    curator = CuratorService(
        SqliteMemoryUnitOfWork(db),
        tier2_config=Tier2AutoApplyConfig.from_pairs([("default", "proj-1")]),
    )
    candidate = _ingest(curator, "candidate memory")
    version_id = _version_id(db, candidate)
    promote = curator.create_proposal(
        tenant_id="default",
        project_id="proj-1",
        origin=ProposalOrigin.AGENT,
        summary="promote candidate",
        actor="agent-1",
        operations=(
            PromoteOperation(
                op="promote",
                memory_id=candidate,
                version_id=version_id,
                reason="reviewed",
            ),
        ),
    )
    untrusted = _ingest(
        curator,
        "untrusted memory",
        key="untrusted-key",
        channel=IngestionChannel.TOOL_OUTPUT,
    )
    reinforce = _reinforce_proposal(curator, db, untrusted)

    assert promote.tier is ProposalTier.TIER_3
    assert promote.status is ProposalStatus.PENDING
    assert reinforce.status is ProposalStatus.PENDING
    assert (
        _count(
            db,
            "memory_items",
            where=f"WHERE id = '{candidate}' AND state = 'CANDIDATE'",
        )
        == 1
    )
    assert _count(db, "memory_proposal_inverses") == 0
    assert _count(db, "memory_proposal_decisions") == 0


def test_tier_3_create_and_supersede_stay_pending_when_enabled(
    db: sqlite3.Connection,
) -> None:
    curator = CuratorService(
        SqliteMemoryUnitOfWork(db),
        tier2_config=Tier2AutoApplyConfig.from_pairs([("default", "proj-1")]),
    )
    memory_id = _ingest(curator, "current decision", kind=MemoryKind.DECISION, topic_key="db")
    curator.promote(memory_id, actor="reviewer")
    version_id = _version_id(db, memory_id)

    created = curator.create_proposal(
        tenant_id="default",
        project_id="proj-1",
        origin=ProposalOrigin.AGENT,
        summary="new fact",
        actor="agent-1",
        operations=(CreateOperation(op="create", content="unreviewed fact"),),
    )
    superseded = curator.create_proposal(
        tenant_id="default",
        project_id="proj-1",
        origin=ProposalOrigin.AGENT,
        summary="replace decision",
        actor="agent-1",
        operations=(
            SupersedeOperation(
                op="supersede",
                memory_id=memory_id,
                version_id=version_id,
                content="replacement decision",
                kind=MemoryKind.DECISION,
                topic_key="db",
                since=NOW,
                reason="changed decision",
            ),
        ),
    )

    assert created.tier is ProposalTier.TIER_3 and created.status is ProposalStatus.PENDING
    assert superseded.tier is ProposalTier.TIER_3 and superseded.status is ProposalStatus.PENDING
    assert _count(db, "memory_proposal_inverses") == 0
    assert _count(db, "memory_proposal_decisions") == 0


def test_auto_apply_failure_rolls_back_and_leaves_pending_without_inverse_rows(
    db: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    curator = CuratorService(
        SqliteMemoryUnitOfWork(db),
        tier2_config=Tier2AutoApplyConfig.from_pairs([("default", "proj-1")]),
    )
    memory_id = _ingest(curator, "trusted fact whose apply fails")
    evidence_before = _count(db, "memory_evidence")
    events_before = _count(db, "memory_events")
    items_before = _count(db, "memory_items")

    def fail(*args: object, **kwargs: object) -> str:
        raise RuntimeError("forced apply failure")

    monkeypatch.setattr(curator, "_apply_reinforce", fail)

    proposal = _reinforce_proposal(curator, db, memory_id)

    assert proposal.tier is ProposalTier.TIER_2
    assert proposal.status is ProposalStatus.PENDING
    assert _count(db, "memory_proposal_inverses") == 0
    assert _count(db, "memory_proposal_decisions") == 0
    assert _count(db, "memory_evidence") == evidence_before
    assert _count(db, "memory_events") == events_before
    assert _count(db, "memory_items") == items_before
    assert all(row["action"] != "memory.proposal_auto_applied" for row in _audits(db))


def test_auto_apply_idempotent_replay_writes_nothing_new(db: sqlite3.Connection) -> None:
    curator = CuratorService(
        SqliteMemoryUnitOfWork(db),
        tier2_config=Tier2AutoApplyConfig.from_pairs([("default", "proj-1")]),
    )
    memory_id = _ingest(curator, "trusted fact to replay")
    proposal = _reinforce_proposal(curator, db, memory_id)
    assert proposal.status is ProposalAutomationStatus.AUTO_APPLIED
    counts_before = {
        table: _count(db, table)
        for table in (
            "memory_proposal_inverses",
            "memory_proposal_decisions",
            "memory_evidence",
            "memory_events",
            "audit_events",
        )
    }

    replay = curator.auto_apply_tier2_proposal(
        proposal.id, tenant_id="default", project_id="proj-1"
    )

    assert replay.replayed is True
    assert replay.proposal.status is ProposalAutomationStatus.AUTO_APPLIED
    assert replay.changed_memory_ids == (memory_id,)
    for table, expected in counts_before.items():
        assert _count(db, table) == expected


def test_auto_apply_tenant_and_project_isolation(db: sqlite3.Connection) -> None:
    config = Tier2AutoApplyConfig.from_pairs([("tenant-a", "proj-1")])
    curator = CuratorService(SqliteMemoryUnitOfWork(db), tier2_config=config)
    memory_a = _ingest(curator, "tenant a fact", key="a1", tenant_id="tenant-a")
    memory_b = _ingest(curator, "tenant b fact", key="b1", tenant_id="tenant-b")
    memory_other_project = _ingest(
        curator, "tenant a other project", key="a2", tenant_id="tenant-a", project_id="proj-2"
    )

    applied = _reinforce_proposal(curator, db, memory_a, tenant_id="tenant-a", project_id="proj-1")
    other_tenant = _reinforce_proposal(
        curator, db, memory_b, tenant_id="tenant-b", project_id="proj-1"
    )
    other_project = _reinforce_proposal(
        curator, db, memory_other_project, tenant_id="tenant-a", project_id="proj-2"
    )

    assert applied.status is ProposalAutomationStatus.AUTO_APPLIED
    assert other_tenant.status is ProposalStatus.PENDING
    assert other_project.status is ProposalStatus.PENDING

    with pytest.raises(ProposalConflictError):
        curator.auto_apply_tier2_proposal(applied.id, tenant_id="tenant-b", project_id="proj-1")
    tenant_b_curator = CuratorService(
        SqliteMemoryUnitOfWork(db),
        tier2_config=Tier2AutoApplyConfig.from_pairs([("tenant-b", "proj-1")]),
    )
    with pytest.raises(ProposalNotFoundError):
        tenant_b_curator.auto_apply_tier2_proposal(
            applied.id, tenant_id="tenant-b", project_id="proj-1"
        )
    other_project_curator = CuratorService(
        SqliteMemoryUnitOfWork(db),
        tier2_config=Tier2AutoApplyConfig.from_pairs([("tenant-a", "proj-2")]),
    )
    with pytest.raises(ProposalNotFoundError):
        other_project_curator.auto_apply_tier2_proposal(
            applied.id, tenant_id="tenant-a", project_id="proj-2"
        )
    with pytest.raises(ProposalNotFoundError):
        curator.auto_apply_tier2_proposal(
            other_tenant.id, tenant_id="tenant-a", project_id="proj-1"
        )
    assert _count(db, "memory_proposal_decisions") == 1
    assert _count(db, "memory_proposal_inverses") == 1


def test_auto_apply_is_not_reachable_through_http_api(tmp_settings: Settings) -> None:
    settings = Settings(
        database_path=tmp_settings.database_path,
        sqlite_busy_timeout_ms=1000,
        allowed_hosts=["127.0.0.1", "localhost", "[::1]", "testserver"],
        api_token=API_TOKEN,
    )
    app = create_app(settings)
    headers = {"Authorization": f"Bearer {API_TOKEN}"}
    with TestClient(app, base_url="http://127.0.0.1") as client:
        ingested = client.post(
            "/v1/memory/ingest",
            headers=headers,
            json={
                "project_id": "proj-1",
                "memory_type": "PROJECT_MEMORY",
                "content": "trusted http fact",
                "actor": "developer",
                "session_id": "session-1",
                "harness": "pi",
                "timestamp": "2026-01-02T03:04:05+00:00",
                "event_type": "observation",
                "confidence": "HIGH",
                "source_type": "session",
                "artifact_ref": "artifact-1",
                "evidence_refs": ["artifact-1"],
                "evidence_type": "artifact",
                "idempotency_key": "http-key-1",
            },
        )
        assert ingested.status_code == 201, ingested.text
        memory_id = str(ingested.json()["memory_id"])
        detail = client.get(
            f"/v1/memory/{memory_id}", params={"project_id": "proj-1"}, headers=headers
        )
        assert detail.status_code == 200, detail.text
        version_id = str(detail.json()["version_id"])

        created = client.post(
            "/v1/memory/proposals",
            headers=headers,
            json={
                "project_id": "proj-1",
                "origin": "agent",
                "summary": "reinforce over http",
                "actor": "agent-1",
                "operations": [
                    {
                        "op": "reinforce",
                        "memory_id": memory_id,
                        "version_id": version_id,
                        "reason": "http corroboration",
                        "evidence_ref": "artifact-2",
                    }
                ],
            },
        )
        assert created.status_code == 201, created.text
        body = created.json()
        proposal_id = str(body["id"])
        assert body["status"] == "PENDING"

        auto_route = client.post(
            f"/v1/memory/proposals/{proposal_id}/auto-apply",
            params={"project_id": "proj-1"},
            headers=headers,
            json={"actor": "agent", "idempotency_key": "agent-auto"},
        )
        assert auto_route.status_code in {404, 405}, auto_route.text

    with connection(settings) as conn:
        stored = conn.execute(
            "SELECT status, tier FROM memory_proposals WHERE id = ?", (proposal_id,)
        ).fetchone()
        assert stored is not None and tuple(stored) == ("PENDING", 2)
        assert _count(conn, "memory_proposal_inverses") == 0
        assert _count(conn, "memory_proposal_decisions") == 0
        assert all(row["action"] != "memory.proposal_auto_applied" for row in _audits(conn))
