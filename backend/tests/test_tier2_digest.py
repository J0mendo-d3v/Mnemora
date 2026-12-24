"""Tests for the read-only Tier 2 auto-apply digest (T20c2, S16)."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from mnemora.config.tiering import (
    DEFAULT_TIER2_DIGEST_LIMIT,
    MAX_TIER2_DIGEST_LIMIT,
    TIER2_DIGEST_RECENT_PAST,
    Tier2AutoApplyConfig,
)
from mnemora.curator.proposals import redact_proposal_free_text
from mnemora.curator.service import TIER2_SYSTEM_ACTOR, CuratorService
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
    ProposalTier,
)
from mnemora.proposals.errors import ProposalValidationError
from mnemora.proposals.models import MAX_REASON_CHARS, MemoryProposal, ReinforceOperation

NOW = datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)
PROJECT = "proj-1"
TENANT = "default"


class MutableClock:
    def __init__(self, current: datetime = NOW) -> None:
        self.current = current

    def __call__(self) -> datetime:
        return self.current

    def advance(self, delta: timedelta) -> None:
        self.current = self.current + delta

    def set(self, value: datetime) -> None:
        self.current = value


@pytest.fixture
def db(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    connection = connect(tmp_path / "digest.db", busy_timeout_ms=1000)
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
    tenant_id: str = TENANT,
    project_id: str = PROJECT,
) -> Observation:
    return Observation(
        tenant_id=tenant_id,
        project_id=project_id,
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
    tenant_id: str = TENANT,
    project_id: str = PROJECT,
) -> str:
    result = IngestionGateway(curator).ingest(
        _observation(
            content,
            key=key,
            session_id=session_id,
            tenant_id=tenant_id,
            project_id=project_id,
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
    summary: str = "reinforce memory",
    evidence_ref: str = "artifact-extra",
    tenant_id: str = TENANT,
    project_id: str = PROJECT,
) -> MemoryProposal:
    return curator.create_proposal(
        tenant_id=tenant_id,
        project_id=project_id,
        origin=ProposalOrigin.AGENT,
        summary=summary,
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


def _service(
    db: sqlite3.Connection,
    *,
    clock: MutableClock,
    window: timedelta = timedelta(hours=1),
    enabled: list[tuple[str, str]] | None = None,
) -> CuratorService:
    config = Tier2AutoApplyConfig.from_pairs(
        enabled or [(TENANT, PROJECT)],
        veto_window=window,
    )
    return CuratorService(
        SqliteMemoryUnitOfWork(db),
        tier2_config=config,
        clock=clock,
    )


def _count(connection: sqlite3.Connection, table: str) -> int:
    row = connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()
    assert row is not None
    return int(row[0])


def test_digest_lists_entries_with_window_state_and_is_read_only(
    db: sqlite3.Connection,
) -> None:
    clock = MutableClock(NOW)
    curator = _service(db, clock=clock, window=timedelta(hours=1))
    memory_id = _ingest(
        curator,
        "trusted fact",
        key="human",
        session_id="s-human",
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
    proposal = _reinforce_proposal(curator, db, memory_id, summary="reinforce trusted fact")
    assert proposal.status is ProposalAutomationStatus.AUTO_APPLIED
    audits_before = _count(db, "audit_events")
    events_before = _count(db, "memory_events")
    proposals_before = _count(db, "memory_proposals")

    clock.advance(timedelta(minutes=30))
    page = curator.list_tier2_digest(tenant_id=TENANT, project_id=PROJECT)

    assert page.tenant_id == TENANT
    assert page.project_id == PROJECT
    assert page.generated_at == NOW + timedelta(minutes=30)
    assert page.limit == DEFAULT_TIER2_DIGEST_LIMIT
    assert len(page.entries) == 1
    entry = page.entries[0]
    assert entry.proposal_id == proposal.id
    assert entry.summary == "reinforce trusted fact"
    assert [operation.op for operation in entry.operations] == ["reinforce"]
    assert entry.operations[0].memory_id == memory_id
    assert set(entry.evidence_trust) == {SourceTrust.USER, SourceTrust.AGENT}
    assert entry.applied_at == NOW
    assert entry.window_end == NOW + timedelta(hours=1)
    assert entry.undo_available is True
    assert _count(db, "audit_events") == audits_before
    assert _count(db, "memory_events") == events_before
    assert _count(db, "memory_proposals") == proposals_before

    clock.set(NOW + timedelta(hours=1))
    ended = curator.list_tier2_digest(tenant_id=TENANT, project_id=PROJECT)
    assert len(ended.entries) == 1
    assert ended.entries[0].undo_available is False

    clock.set(NOW + timedelta(hours=1) + TIER2_DIGEST_RECENT_PAST + timedelta(seconds=1))
    stale = curator.list_tier2_digest(tenant_id=TENANT, project_id=PROJECT)
    assert stale.entries == ()


def test_digest_orders_newest_first_with_id_tie_break(db: sqlite3.Connection) -> None:
    clock = MutableClock(NOW)
    curator = _service(db, clock=clock, window=timedelta(days=30))
    memory_id = _ingest(curator, "ordered fact", channel=IngestionChannel.AGENT_ADAPTER)
    same_time_ids: list[str] = []
    for index in range(3):
        proposal = _reinforce_proposal(
            curator,
            db,
            memory_id,
            summary=f"same time {index}",
            evidence_ref=f"ref-{index}",
        )
        same_time_ids.append(proposal.id)

    clock.advance(timedelta(minutes=5))
    newer = _reinforce_proposal(
        curator,
        db,
        memory_id,
        summary="newer",
        evidence_ref="ref-newer",
    )

    page = curator.list_tier2_digest(tenant_id=TENANT, project_id=PROJECT)

    assert [entry.proposal_id for entry in page.entries] == [newer.id, *sorted(same_time_ids)]
    limited = curator.list_tier2_digest(tenant_id=TENANT, project_id=PROJECT, limit=1)
    assert [entry.proposal_id for entry in limited.entries] == [newer.id]
    assert limited.limit == 1


def test_digest_default_and_max_page_size_are_bounded(db: sqlite3.Connection) -> None:
    clock = MutableClock(NOW)
    curator = _service(db, clock=clock, window=timedelta(days=30))
    memory_id = _ingest(curator, "many proposals", channel=IngestionChannel.AGENT_ADAPTER)
    total = DEFAULT_TIER2_DIGEST_LIMIT + 2
    for index in range(total):
        _reinforce_proposal(
            curator,
            db,
            memory_id,
            summary=f"proposal {index}",
            evidence_ref=f"many-{index}",
        )

    default_page = curator.list_tier2_digest(tenant_id=TENANT, project_id=PROJECT)
    assert default_page.limit == DEFAULT_TIER2_DIGEST_LIMIT
    assert len(default_page.entries) == DEFAULT_TIER2_DIGEST_LIMIT

    max_page = curator.list_tier2_digest(
        tenant_id=TENANT,
        project_id=PROJECT,
        limit=MAX_TIER2_DIGEST_LIMIT,
    )
    assert len(max_page.entries) == total
    assert max_page.limit == MAX_TIER2_DIGEST_LIMIT


@pytest.mark.parametrize("limit", [0, -1, MAX_TIER2_DIGEST_LIMIT + 1])
def test_digest_rejects_out_of_range_limit_without_writes(
    db: sqlite3.Connection, limit: int
) -> None:
    clock = MutableClock(NOW)
    curator = _service(db, clock=clock)
    memory_id = _ingest(curator, "limit fact", channel=IngestionChannel.AGENT_ADAPTER)
    _reinforce_proposal(curator, db, memory_id)
    counts_before = {
        table: _count(db, table) for table in ("memory_proposals", "memory_events", "audit_events")
    }

    with pytest.raises(ProposalValidationError, match="limit"):
        curator.list_tier2_digest(tenant_id=TENANT, project_id=PROJECT, limit=limit)

    for table, expected in counts_before.items():
        assert _count(db, table) == expected


def test_digest_is_scoped_by_tenant_and_project(db: sqlite3.Connection) -> None:
    clock = MutableClock(NOW)
    config = Tier2AutoApplyConfig.from_pairs(
        [("tenant-a", PROJECT), ("tenant-b", PROJECT), ("tenant-a", "proj-2")],
        veto_window=timedelta(hours=1),
    )
    curator = CuratorService(
        SqliteMemoryUnitOfWork(db),
        tier2_config=config,
        clock=clock,
    )
    memory_a = _ingest(
        curator,
        "tenant a project one",
        key="a1",
        tenant_id="tenant-a",
        project_id=PROJECT,
    )
    memory_b = _ingest(
        curator,
        "tenant b project one",
        key="b1",
        tenant_id="tenant-b",
        project_id=PROJECT,
    )
    memory_other = _ingest(
        curator,
        "tenant a project two",
        key="a2",
        tenant_id="tenant-a",
        project_id="proj-2",
    )
    proposal_a = _reinforce_proposal(
        curator, db, memory_a, tenant_id="tenant-a", project_id=PROJECT
    )
    proposal_b = _reinforce_proposal(
        curator, db, memory_b, tenant_id="tenant-b", project_id=PROJECT
    )
    proposal_other = _reinforce_proposal(
        curator, db, memory_other, tenant_id="tenant-a", project_id="proj-2"
    )

    assert [
        entry.proposal_id
        for entry in curator.list_tier2_digest(tenant_id="tenant-a", project_id=PROJECT).entries
    ] == [proposal_a.id]
    assert [
        entry.proposal_id
        for entry in curator.list_tier2_digest(tenant_id="tenant-b", project_id=PROJECT).entries
    ] == [proposal_b.id]
    assert [
        entry.proposal_id
        for entry in curator.list_tier2_digest(tenant_id="tenant-a", project_id="proj-2").entries
    ] == [proposal_other.id]
    assert curator.list_tier2_digest(tenant_id="tenant-b", project_id="proj-2").entries == ()


def test_digest_redaction_scrubs_all_free_text_and_preserves_structure() -> None:
    operation = ReinforceOperation.model_construct(
        op="reinforce",
        memory_id="memory-1",
        version_id="version-1",
        reason="token=supersecretvalue",
        evidence_ref="github_pat_11ABCDEFG0123456789_abcdefghijklmnopqrstuvwxyz",
        evidence_type="artifact",
        excerpt="contraseña: supersecretvalue",
    )
    proposal = MemoryProposal.model_construct(
        id="proposal-1",
        tenant_id=TENANT,
        project_id=PROJECT,
        origin=ProposalOrigin.AGENT,
        status=ProposalAutomationStatus.AUTO_APPLIED,
        tier=ProposalTier.TIER_2,
        summary="summary DB_PASSWORD=hunter2hunter2",
        operations=(operation,),
        base_versions={"memory-1": "version-1"},
        base_states={},
        created_at=NOW,
        decided_at=NOW,
        decided_by=TIER2_SYSTEM_ACTOR,
    )

    redacted = redact_proposal_free_text(proposal)

    assert "hunter2hunter2" not in redacted.summary
    assert "[REDACTED]" in redacted.summary
    redacted_operation = redacted.operations[0]
    assert redacted_operation.op == "reinforce"
    assert redacted_operation.memory_id == "memory-1"
    assert redacted_operation.version_id == "version-1"
    assert "supersecretvalue" not in redacted_operation.reason
    assert "[REDACTED]" in redacted_operation.reason
    assert "abcdefghijklmnop" not in str(redacted_operation.evidence_ref)
    assert "[REDACTED]" in str(redacted_operation.evidence_ref)
    assert "supersecretvalue" not in str(redacted_operation.excerpt)
    assert "[REDACTED]" in str(redacted_operation.excerpt)


def test_redaction_survives_a_redacted_value_growing_past_a_field_limit() -> None:
    # "a://u:p@" is 8 chars and matches the URL-credentials pattern; the
    # [REDACTED] marker is 10 chars, so redacting a max-length reason grows it
    # past MAX_REASON_CHARS. Redaction must not re-validate or fail the digest.
    secret = "a://u:p@"
    reason = ("a" * (MAX_REASON_CHARS - len(secret) - 1)) + " " + secret
    assert len(reason) == MAX_REASON_CHARS
    operation = ReinforceOperation.model_construct(
        op="reinforce",
        memory_id="memory-1",
        version_id="version-1",
        reason=reason,
        evidence_ref=None,
        evidence_type="artifact",
        excerpt=None,
    )
    proposal = MemoryProposal.model_construct(
        id="proposal-growing-redaction",
        tenant_id=TENANT,
        project_id=PROJECT,
        origin=ProposalOrigin.AGENT,
        status=ProposalAutomationStatus.AUTO_APPLIED,
        tier=ProposalTier.TIER_2,
        summary="summary",
        operations=(operation,),
        base_versions={"memory-1": "version-1"},
        base_states={},
        created_at=NOW,
        decided_at=NOW,
        decided_by=TIER2_SYSTEM_ACTOR,
    )

    redacted = redact_proposal_free_text(proposal)

    redacted_reason = redacted.operations[0].reason
    assert secret not in redacted_reason
    assert "[REDACTED]" in redacted_reason
    assert len(redacted_reason) > MAX_REASON_CHARS
