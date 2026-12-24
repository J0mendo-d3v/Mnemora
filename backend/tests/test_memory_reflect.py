"""Acceptance tests for deterministic reflection proposals (T16, S10)."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from mnemora.config.tiering import Tier2AutoApplyConfig
from mnemora.curator.service import CuratorService
from mnemora.infra.sqlite.connection import connect
from mnemora.infra.sqlite.memory_uow import SqliteMemoryUnitOfWork
from mnemora.infra.sqlite.migrations import apply_migrations
from mnemora.ingestion.gateway import IngestionGateway
from mnemora.ingestion.observation import Observation
from mnemora.memory.enums import (
    Confidence,
    FeedbackOutcome,
    IngestionChannel,
    MemoryState,
    MemoryType,
    SourceTrust,
)
from mnemora.memory.feedback import (
    MAX_REFLECT_PROPOSALS,
    REFLECT_ACTOR,
    UNUSED_REVIEW_AFTER_DAYS,
)
from mnemora.proposals.enums import ProposalOrigin, ProposalStatus, ProposalTier
from mnemora.proposals.models import DeprecateOperation, ReinforceOperation
from mnemora.proposals.tiering import TierEvidence, TierMemory, classify_proposal_tier

NOW = datetime(2030, 1, 2, 3, 4, 5, tzinfo=UTC)
TENANT = "default"
PROJECT = "proj-1"


class MutableClock:
    def __init__(self, current: datetime = NOW) -> None:
        self.current = current

    def __call__(self) -> datetime:
        return self.current

    def advance(self, delta: timedelta) -> None:
        self.current = self.current + delta


@pytest.fixture
def connection(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    conn = connect(tmp_path / "reflect.db", busy_timeout_ms=1000)
    apply_migrations(conn)
    try:
        yield conn
    finally:
        conn.close()


@pytest.fixture
def clock() -> MutableClock:
    return MutableClock(NOW)


@pytest.fixture
def curator(connection: sqlite3.Connection, clock: MutableClock) -> CuratorService:
    return CuratorService(SqliteMemoryUnitOfWork(connection), clock=clock)


def _ingest(
    curator: CuratorService,
    content: str,
    *,
    key: str,
    session_id: str = "session-1",
    tenant_id: str = TENANT,
    project_id: str = PROJECT,
    kind: str = "fact",
    confidence: Confidence = Confidence.HIGH,
    channel: IngestionChannel = IngestionChannel.AGENT_ADAPTER,
) -> str:
    observation = Observation(
        tenant_id=tenant_id,
        project_id=project_id,
        memory_type=MemoryType.PROJECT_MEMORY,
        content=content,
        actor="developer",
        session_id=session_id,
        harness="pi",
        timestamp=curator._now(),
        event_type="observation",
        confidence=confidence,
        source_type="session",
        artifact_ref=f"artifact-{key}",
        evidence_refs=(f"artifact-{key}",),
        evidence_type="artifact",
        idempotency_key=key,
        kind=kind,  # type: ignore[arg-type]
    )
    return IngestionGateway(curator).ingest(observation, channel=channel).memory_id


def _active(curator: CuratorService, content: str, **kwargs: object) -> str:
    memory_id = _ingest(curator, content, **kwargs)
    curator.promote(memory_id, actor="reviewer")
    return memory_id


def _feedback(
    curator: CuratorService,
    memory_id: str,
    *,
    session_id: str,
    outcome: FeedbackOutcome = FeedbackOutcome.USEFUL,
    channel: IngestionChannel = IngestionChannel.AGENT_ADAPTER,
) -> None:
    curator.record_feedback(
        memory_id,
        tenant_id=TENANT,
        project_id=PROJECT,
        session_id=session_id,
        outcome=outcome,
        actor="developer",
        channel=channel,
    )


def _count(connection: sqlite3.Connection, table: str) -> int:
    row = connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()
    assert row is not None
    return int(row[0])


def test_reflect_proposes_raising_confidence_only_after_two_useful_outcomes(
    connection: sqlite3.Connection, curator: CuratorService
) -> None:
    memory = _active(curator, "Deploy uses WAL mode", key="wal", confidence=Confidence.LOW)
    _feedback(curator, memory, session_id="s1")

    assert curator.reflect(tenant_id=TENANT, project_id=PROJECT) == ()
    assert _count(connection, "memory_proposals") == 0

    _feedback(curator, memory, session_id="s2")
    proposals = curator.reflect(tenant_id=TENANT, project_id=PROJECT)

    assert len(proposals) == 1
    proposal = proposals[0]
    assert proposal.origin is ProposalOrigin.REFLECT
    assert proposal.status is ProposalStatus.PENDING
    assert proposal.tier is ProposalTier.TIER_3
    assert proposal.summary
    assert proposal.base_versions[memory]
    operation = proposal.operations[0]
    assert isinstance(operation, ReinforceOperation)
    assert operation.memory_id == memory
    assert operation.confidence is Confidence.MEDIUM
    row = connection.execute(
        "SELECT state, confidence FROM memory_items WHERE id = ?", (memory,)
    ).fetchone()
    assert row is not None and tuple(row) == (MemoryState.ACTIVE.value, "LOW")

    repeated = curator.reflect(tenant_id=TENANT, project_id=PROJECT)
    assert repeated == ()
    assert _count(connection, "memory_proposals") == 1

    applied = curator.apply_proposal(
        proposal.id,
        tenant_id=TENANT,
        project_id=PROJECT,
        actor="reviewer",
        idempotency_key="apply-confidence",
    )
    assert applied.changed_memory_ids == (memory,)
    row = connection.execute(
        "SELECT state, confidence FROM memory_items WHERE id = ?", (memory,)
    ).fetchone()
    assert row is not None and tuple(row) == (MemoryState.ACTIVE.value, "MEDIUM")


def test_reflect_confidence_raise_uses_decayed_weight_and_human_priority(
    connection: sqlite3.Connection, clock: MutableClock, curator: CuratorService
) -> None:
    memory = _active(curator, "Deploy uses WAL mode", key="wal", confidence=Confidence.LOW)
    _feedback(curator, memory, session_id="s1")
    _feedback(curator, memory, session_id="s2")
    clock.advance(timedelta(days=400))

    proposals = curator.reflect(tenant_id=TENANT, project_id=PROJECT)
    assert not any(
        isinstance(op, ReinforceOperation) and op.confidence is not None
        for proposal in proposals
        for op in proposal.operations
    )

    human_memory = _active(curator, "Deploy uses PostgreSQL", key="pg", confidence=Confidence.LOW)
    _feedback(curator, human_memory, session_id="s1", channel=IngestionChannel.HUMAN)
    _feedback(curator, human_memory, session_id="s2", channel=IngestionChannel.AGENT_ADAPTER)
    proposals = curator.reflect(tenant_id=TENANT, project_id=PROJECT)
    targeted = [
        proposal
        for proposal in proposals
        if any(
            isinstance(op, ReinforceOperation) and op.memory_id == human_memory
            for op in proposal.operations
        )
    ]
    assert len(targeted) == 1


def test_reflect_flags_conflicts_through_existing_detection_without_changing_state(
    connection: sqlite3.Connection, curator: CuratorService
) -> None:
    first = _active(curator, "PostgreSQL 16 con pgvector", key="pg-1")
    second = _active(curator, "PostgreSQL 16 con pgvector,", key="pg-2")
    proposals = curator.reflect(tenant_id=TENANT, project_id=PROJECT)

    assert len(proposals) == 1
    proposal = proposals[0]
    assert proposal.origin is ProposalOrigin.REFLECT
    assert proposal.status is ProposalStatus.PENDING
    assert proposal.tier is ProposalTier.TIER_3
    assert proposal.operations[0].op in {"merge", "supersede"}
    states = {
        str(row["id"]): str(row["state"])
        for row in connection.execute("SELECT id, state FROM memory_items").fetchall()
    }
    assert states == {first: "ACTIVE", second: "ACTIVE"}

    assert curator.reflect(tenant_id=TENANT, project_id=PROJECT) == ()
    assert _count(connection, "memory_proposals") == 1


def test_reflect_proposes_reviewing_old_unused_memories_without_changing_state(
    connection: sqlite3.Connection, clock: MutableClock, curator: CuratorService
) -> None:
    old = _active(curator, "Old fact nobody used", key="old")
    fresh = _active(curator, "Fresh fact", key="fresh")
    used = _active(curator, "Old but used fact", key="used")
    clock.advance(timedelta(days=120))
    _feedback(curator, fresh, session_id="s-fresh")
    _feedback(curator, used, session_id="s-used")
    clock.advance(timedelta(days=60))

    proposals = curator.reflect(tenant_id=TENANT, project_id=PROJECT)

    unused = [
        proposal
        for proposal in proposals
        if any(
            isinstance(op, DeprecateOperation) and op.memory_id == old for op in proposal.operations
        )
    ]
    assert len(unused) == 1
    proposal = unused[0]
    assert proposal.origin is ProposalOrigin.REFLECT
    assert proposal.tier is ProposalTier.TIER_3
    assert all(op.memory_id != fresh for p in proposals for op in p.operations)
    assert all(
        op.memory_id != used
        for p in proposals
        for op in p.operations
        if isinstance(op, DeprecateOperation)
    )
    operation = proposal.operations[0]
    assert isinstance(operation, DeprecateOperation)
    assert "unused" in operation.reason.lower()
    assert UNUSED_REVIEW_AFTER_DAYS == 90
    row = connection.execute("SELECT state FROM memory_items WHERE id = ?", (old,)).fetchone()
    assert row is not None and str(row[0]) == "ACTIVE"

    assert curator.reflect(tenant_id=TENANT, project_id=PROJECT) == ()
    assert _count(connection, "memory_proposals") == 1


def test_reflect_is_bounded_and_scoped_to_tenant_and_project(
    connection: sqlite3.Connection, clock: MutableClock, curator: CuratorService
) -> None:
    for index in range(25):
        _active(
            curator,
            f"memoria antigua unica numero {index} {index * 7919}",
            key=f"old-{index}",
        )
    _active(
        curator,
        "otro tenant viejo unico",
        key="other",
        tenant_id="tenant-b",
    )
    clock.advance(timedelta(days=120))

    other = curator.reflect(tenant_id="tenant-b", project_id="proj-other")
    assert other == ()
    other_tenant = curator.reflect(tenant_id="tenant-b", project_id=PROJECT)
    assert all(
        operation.memory_id
        not in {
            str(row["id"])
            for row in connection.execute(
                "SELECT id FROM memory_items WHERE tenant_id = 'default'"
            ).fetchall()
        }
        for proposal in other_tenant
        for operation in proposal.operations
        if hasattr(operation, "memory_id")
    )

    proposals = curator.reflect(tenant_id=TENANT, project_id=PROJECT)
    assert len(proposals) == MAX_REFLECT_PROPOSALS
    assert all(proposal.tier is ProposalTier.TIER_3 for proposal in proposals)
    assert all(proposal.status is ProposalStatus.PENDING for proposal in proposals)


def test_feedback_and_reflect_proposals_fail_closed_to_tier_three_even_with_tier2_enabled(
    connection: sqlite3.Connection, clock: MutableClock
) -> None:
    classifier_tier = classify_proposal_tier(
        [
            {
                "op": "reinforce",
                "memory_id": "memory-1",
                "confidence": "HIGH",
            }
        ],
        evidence=[TierEvidence("memory-1", SourceTrust.USER, origin="session-1")],
        memories={"memory-1": TierMemory("memory-1", "fact", SourceTrust.USER)},
    )
    assert classifier_tier is ProposalTier.TIER_3

    curator = CuratorService(
        SqliteMemoryUnitOfWork(connection),
        clock=clock,
        tier2_config=Tier2AutoApplyConfig.from_pairs([(TENANT, PROJECT)]),
    )
    memory = _active(curator, "Deploy uses WAL mode", key="wal", confidence=Confidence.LOW)
    _feedback(curator, memory, session_id="s1")
    _feedback(curator, memory, session_id="s2")
    corrected = curator.record_feedback(
        memory,
        tenant_id=TENANT,
        project_id=PROJECT,
        session_id="s3",
        outcome=FeedbackOutcome.CORRECTED,
        actor="developer",
        channel=IngestionChannel.AGENT_ADAPTER,
        content="Deploy uses PostgreSQL",
    )
    assert corrected.proposal is not None
    assert corrected.proposal.tier is ProposalTier.TIER_3
    assert corrected.proposal.status is ProposalStatus.PENDING

    proposals = curator.reflect(tenant_id=TENANT, project_id=PROJECT)
    assert proposals
    assert all(proposal.tier is ProposalTier.TIER_3 for proposal in proposals)
    assert all(proposal.status is ProposalStatus.PENDING for proposal in proposals)
    assert all(proposal.decided_by != "system:tier2" for proposal in proposals)
    assert _count(connection, "memory_proposal_inverses") == 0
    row = connection.execute(
        "SELECT confidence FROM memory_items WHERE id = ?", (memory,)
    ).fetchone()
    assert row is not None and str(row[0]) == "LOW"
    assert REFLECT_ACTOR


def test_reflect_rejects_blank_scope_without_writing(
    connection: sqlite3.Connection, curator: CuratorService
) -> None:
    from mnemora.proposals.errors import ProposalValidationError

    before = _count(connection, "memory_proposals")
    for tenant_id, project_id in (("", PROJECT), ("   ", PROJECT), (TENANT, ""), (TENANT, "  ")):
        with pytest.raises(ProposalValidationError):
            curator.reflect(tenant_id=tenant_id, project_id=project_id)
    assert _count(connection, "memory_proposals") == before
