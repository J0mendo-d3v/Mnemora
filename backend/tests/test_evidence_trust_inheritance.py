"""Tests for evidence trust inheritance across proposal operations (T20c2, S16)."""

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
from mnemora.proposals.models import (
    CreateOperation,
    MemoryProposal,
    ReinforceOperation,
    SupersedeOperation,
)

NOW = datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)
PROJECT = "proj-1"
TENANT = "default"
HUMAN = "human-reviewer"


@pytest.fixture
def db(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    connection = connect(tmp_path / "inheritance.db", busy_timeout_ms=1000)
    apply_migrations(connection)
    try:
        yield connection
    finally:
        connection.close()


def _observation(
    content: str,
    *,
    key: str = "key-1",
    session_id: str = "session-1",
) -> Observation:
    return Observation(
        tenant_id=TENANT,
        project_id=PROJECT,
        memory_type=MemoryType.PROJECT_MEMORY,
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
        kind=MemoryKind.FACT,
    )


def _ingest(
    curator: CuratorService,
    content: str,
    *,
    key: str = "key-1",
    session_id: str = "session-1",
    channel: IngestionChannel = IngestionChannel.AGENT_ADAPTER,
) -> str:
    result = IngestionGateway(curator).ingest(
        _observation(content, key=key, session_id=session_id),
        channel=channel,
    )
    return result.memory_id


def _enabled(db: sqlite3.Connection) -> CuratorService:
    return CuratorService(
        SqliteMemoryUnitOfWork(db),
        tier2_config=Tier2AutoApplyConfig.from_pairs([(TENANT, PROJECT)]),
        clock=lambda: NOW,
    )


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
    evidence_ref: str = "artifact-extra",
) -> MemoryProposal:
    return curator.create_proposal(
        tenant_id=TENANT,
        project_id=PROJECT,
        origin=ProposalOrigin.AGENT,
        summary="reinforce memory",
        actor="agent-1",
        operations=(
            ReinforceOperation(
                op="reinforce",
                memory_id=memory_id,
                version_id=_version_id(connection, memory_id),
                reason="additional corroboration",
                evidence_ref=evidence_ref,
            ),
        ),
    )


def _trust_by_reference(connection: sqlite3.Connection, memory_id: str) -> dict[str, str]:
    rows = connection.execute(
        "SELECT reference, source_trust FROM memory_evidence WHERE memory_id = ?",
        (memory_id,),
    ).fetchall()
    return {str(row["reference"]): str(row["source_trust"]) for row in rows}


def test_reinforce_evidence_inherits_min_trust_and_later_proposals_stay_tier_2(
    db: sqlite3.Connection,
) -> None:
    curator = _enabled(db)
    memory_id = _ingest(
        curator,
        "trusted fact",
        key="user",
        session_id="s-user",
        channel=IngestionChannel.CLI,
    )
    _ingest(
        curator,
        "trusted fact",
        key="agent",
        session_id="s-agent",
        channel=IngestionChannel.AGENT_ADAPTER,
    )
    curator.promote(memory_id, actor="reviewer")

    first = _reinforce_proposal(curator, db, memory_id, evidence_ref="artifact-extra-1")

    assert first.status is ProposalAutomationStatus.AUTO_APPLIED
    assert _trust_by_reference(db, memory_id)["artifact-extra-1"] == SourceTrust.AGENT.value

    second = _reinforce_proposal(curator, db, memory_id, evidence_ref="artifact-extra-2")

    assert second.tier is ProposalTier.TIER_2
    assert second.status is ProposalAutomationStatus.AUTO_APPLIED
    assert _trust_by_reference(db, memory_id)["artifact-extra-2"] == SourceTrust.AGENT.value


def test_reinforce_with_no_cited_evidence_creates_untrusted_evidence(
    db: sqlite3.Connection,
) -> None:
    curator = _enabled(db)
    memory_id = _ingest(
        curator,
        "fact with removed evidence",
        key="user",
        session_id="s-user",
        channel=IngestionChannel.CLI,
    )
    db.execute("DELETE FROM memory_evidence WHERE memory_id = ?", (memory_id,))
    curator.promote(memory_id, actor="reviewer")

    proposal = _reinforce_proposal(curator, db, memory_id, evidence_ref="artifact-new")

    assert proposal.tier is ProposalTier.TIER_3
    assert proposal.status is ProposalStatus.PENDING
    curator.apply_proposal(
        proposal.id,
        tenant_id=TENANT,
        project_id=PROJECT,
        actor=HUMAN,
        idempotency_key="apply-no-evidence",
    )
    assert _trust_by_reference(db, memory_id)["artifact-new"] == SourceTrust.UNTRUSTED.value


def test_reinforce_evidence_never_exceeds_untrusted_cited_evidence(
    db: sqlite3.Connection,
) -> None:
    curator = _enabled(db)
    memory_id = _ingest(
        curator,
        "untrusted fact",
        key="untrusted",
        session_id="s-tool",
        channel=IngestionChannel.TOOL_OUTPUT,
    )

    proposal = _reinforce_proposal(curator, db, memory_id, evidence_ref="artifact-extra")

    assert proposal.tier is ProposalTier.TIER_3
    curator.apply_proposal(
        proposal.id,
        tenant_id=TENANT,
        project_id=PROJECT,
        actor=HUMAN,
        idempotency_key="apply-untrusted",
    )
    assert _trust_by_reference(db, memory_id)["artifact-extra"] == SourceTrust.UNTRUSTED.value


def test_supersede_proposal_inherits_min_trust_of_previous_evidence(
    db: sqlite3.Connection,
) -> None:
    curator = _enabled(db)
    previous_id = _ingest(
        curator,
        "old fact",
        key="user",
        session_id="s-user",
        channel=IngestionChannel.CLI,
    )
    _ingest(
        curator,
        "old fact",
        key="agent",
        session_id="s-agent",
        channel=IngestionChannel.AGENT_ADAPTER,
    )
    curator.promote(previous_id, actor="reviewer")
    proposal = curator.create_proposal(
        tenant_id=TENANT,
        project_id=PROJECT,
        origin=ProposalOrigin.AGENT,
        summary="replace old fact",
        actor="agent-1",
        operations=(
            SupersedeOperation(
                op="supersede",
                memory_id=previous_id,
                version_id=_version_id(db, previous_id),
                content="new fact",
                evidence_type="artifact",
                evidence_refs=("artifact-new",),
                since=NOW + timedelta(minutes=1),
                reason="fact changed",
            ),
        ),
    )
    assert proposal.tier is ProposalTier.TIER_3

    result = curator.apply_proposal(
        proposal.id,
        tenant_id=TENANT,
        project_id=PROJECT,
        actor=HUMAN,
        idempotency_key="apply-supersede",
    )

    new_memory_id = next(
        changed_id for changed_id in result.changed_memory_ids if changed_id != previous_id
    )
    item = db.execute(
        "SELECT source_trust FROM memory_items WHERE id = ?", (new_memory_id,)
    ).fetchone()
    assert item is not None and str(item[0]) == SourceTrust.AGENT.value
    evidence = db.execute(
        "SELECT source_trust FROM memory_evidence WHERE memory_id = ?", (new_memory_id,)
    ).fetchall()
    assert {str(row[0]) for row in evidence} == {SourceTrust.AGENT.value}


def test_create_proposal_evidence_defaults_to_untrusted(db: sqlite3.Connection) -> None:
    curator = _enabled(db)
    proposal = curator.create_proposal(
        tenant_id=TENANT,
        project_id=PROJECT,
        origin=ProposalOrigin.AGENT,
        summary="draft new fact",
        actor="agent-1",
        operations=(
            CreateOperation(
                op="create",
                content="proposal-created fact",
                artifact_ref="artifact-created",
                evidence_refs=("artifact-created",),
            ),
        ),
    )

    result = curator.apply_proposal(
        proposal.id,
        tenant_id=TENANT,
        project_id=PROJECT,
        actor=HUMAN,
        idempotency_key="apply-create",
    )

    new_memory_id = result.changed_memory_ids[0]
    item = db.execute(
        "SELECT source_trust FROM memory_items WHERE id = ?", (new_memory_id,)
    ).fetchone()
    assert item is not None and str(item[0]) == SourceTrust.UNTRUSTED.value
    evidence = db.execute(
        "SELECT source_trust FROM memory_evidence WHERE memory_id = ?", (new_memory_id,)
    ).fetchall()
    assert {str(row[0]) for row in evidence} == {SourceTrust.UNTRUSTED.value}


def test_proposal_operations_cannot_declare_source_trust() -> None:
    with pytest.raises(ValueError):
        ReinforceOperation(
            op="reinforce",
            memory_id="memory-1",
            version_id="version-1",
            reason="reason",
            source_trust="USER",  # type: ignore[call-arg]
        )
