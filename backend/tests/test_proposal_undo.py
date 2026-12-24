"""Tests for Tier 2 veto-window undo and service re-classification (T20c1, S16)."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
import structlog.testing

from mnemora.config.tiering import (
    DEFAULT_VETO_WINDOW,
    MAX_VETO_WINDOW,
    MIN_VETO_WINDOW,
    Tier2AutoApplyConfig,
)
from mnemora.curator import service as service_module
from mnemora.curator.service import (
    TIER2_SYSTEM_ACTOR,
    CuratorService,
    tier2_undo_key,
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
)
from mnemora.memory.validity import canonical_utc_text
from mnemora.proposals.enums import (
    ProposalAutomationStatus,
    ProposalOrigin,
    ProposalStatus,
    ProposalTier,
)
from mnemora.proposals.errors import (
    ProposalConflictError,
    ProposalNotFoundError,
    ProposalStaleError,
    ProposalValidationError,
)
from mnemora.proposals.models import ReinforceOperation
from mnemora.proposals.tiering import TierEvidence, TierMemory, classify_proposal_tier

NOW = datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)
PROJECT = "proj-1"
TENANT = "default"
HUMAN = "human-reviewer"


class MutableClock:
    def __init__(self, current: datetime = NOW) -> None:
        self.current = current

    def __call__(self) -> datetime:
        return self.current

    def set(self, value: datetime) -> None:
        self.current = value

    def advance(self, delta: timedelta) -> None:
        self.current = self.current + delta


@pytest.fixture
def db(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    connection = connect(tmp_path / "undo.db", busy_timeout_ms=1000)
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
    kind: MemoryKind = MemoryKind.FACT,
    topic_key: str | None = None,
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
    tenant_id: str = TENANT,
    project_id: str = PROJECT,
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
    tenant_id: str = TENANT,
    project_id: str = PROJECT,
    evidence_ref: str | None = "artifact-extra",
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
                reason="additional corroboration",
                evidence_ref=evidence_ref,
            ),
        ),
    )


def _enabled(
    db: sqlite3.Connection,
    *,
    clock: MutableClock | None = None,
    window: timedelta = DEFAULT_VETO_WINDOW,
    overrides: dict[tuple[str, str], timedelta] | None = None,
    enabled: list[tuple[str, str]] | None = None,
) -> CuratorService:
    config = Tier2AutoApplyConfig.from_pairs(
        enabled or [(TENANT, PROJECT)],
        veto_window=window,
        veto_windows=overrides,
    )
    return CuratorService(
        SqliteMemoryUnitOfWork(db),
        tier2_config=config,
        clock=clock if clock is not None else MutableClock(NOW),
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


def _evidence_ids(connection: sqlite3.Connection, memory_id: str) -> list[str]:
    return [
        str(row[0])
        for row in connection.execute(
            "SELECT id FROM memory_evidence WHERE memory_id = ? ORDER BY id", (memory_id,)
        ).fetchall()
    ]


def _item_row(connection: sqlite3.Connection, memory_id: str) -> tuple[object, ...]:
    row = connection.execute(
        "SELECT state, confidence, kind, valid_from, valid_to, superseded_by, "
        "source_trust, current_version_id, updated_at FROM memory_items WHERE id = ?",
        (memory_id,),
    ).fetchone()
    assert row is not None
    return tuple(row)


def test_undo_restores_exact_prior_state_and_audits_the_human_actor(
    db: sqlite3.Connection,
) -> None:
    clock = MutableClock(NOW)
    curator = _enabled(db, clock=clock)
    memory_id = _ingest(curator, "trusted fact")
    curator.promote(memory_id, actor="reviewer")
    item_before = _item_row(db, memory_id)
    evidence_before = _evidence_ids(db, memory_id)

    proposal = _reinforce_proposal(curator, db, memory_id)
    assert proposal.status is ProposalAutomationStatus.AUTO_APPLIED
    applied_at = proposal.decided_at
    assert applied_at is not None
    assert proposal.decided_by == TIER2_SYSTEM_ACTOR
    assert len(_evidence_ids(db, memory_id)) == len(evidence_before) + 1

    clock.advance(timedelta(minutes=5))
    result = curator.undo_tier2_proposal(
        proposal.id,
        tenant_id=TENANT,
        project_id=PROJECT,
        actor=HUMAN,
    )

    assert result.proposal.status is ProposalAutomationStatus.REVERTED
    assert result.proposal.decided_at == applied_at
    assert result.proposal.decided_by == TIER2_SYSTEM_ACTOR
    assert result.changed_memory_ids == (memory_id,)
    assert _item_row(db, memory_id) == item_before
    assert _evidence_ids(db, memory_id) == evidence_before
    stored = db.execute(
        "SELECT status, decided_by, decided_at FROM memory_proposals WHERE id = ?",
        (proposal.id,),
    ).fetchone()
    assert stored is not None
    assert tuple(stored) == (
        "REVERTED",
        TIER2_SYSTEM_ACTOR,
        canonical_utc_text(NOW),
    )
    reverted = [row for row in _audits(db) if row["action"] == "memory.proposal_reverted"]
    assert len(reverted) == 1
    assert reverted[0]["actor"] == HUMAN
    assert reverted[0]["subject_type"] == "memory_proposal"
    assert reverted[0]["subject_id"] == proposal.id
    assert reverted[0]["payload"]["reverted_memory_ids"] == [memory_id]
    assert reverted[0]["payload"]["applied_at"] == canonical_utc_text(NOW)
    assert reverted[0]["payload"]["applied_by"] == TIER2_SYSTEM_ACTOR
    decision = db.execute(
        "SELECT action, idempotency_key, actor FROM memory_proposal_decisions "
        "WHERE idempotency_key = ?",
        (tier2_undo_key(TENANT, PROJECT, proposal.id),),
    ).fetchone()
    assert decision is not None
    assert tuple(decision) == ("reject", tier2_undo_key(TENANT, PROJECT, proposal.id), HUMAN)


def test_undo_accepts_legacy_inverse_snapshot_without_evidence_trust(
    db: sqlite3.Connection,
) -> None:
    curator = _enabled(db)
    memory_id = _ingest(curator, "trusted fact with a legacy inverse")
    curator.promote(memory_id, actor="reviewer")
    item_before = _item_row(db, memory_id)
    evidence_before = _evidence_ids(db, memory_id)
    proposal = _reinforce_proposal(curator, db, memory_id)
    assert proposal.status is ProposalAutomationStatus.AUTO_APPLIED

    db.execute(
        "CREATE TEMP TABLE legacy_inverse AS "
        "SELECT * FROM memory_proposal_inverses WHERE proposal_id = ?",
        (proposal.id,),
    )
    db.execute(
        "UPDATE legacy_inverse "
        "SET before_snapshot = json_remove(before_snapshot, '$.evidence_trust')"
    )
    db.execute("UPDATE memory_proposals SET status = 'REJECTED' WHERE id = ?", (proposal.id,))
    db.execute("DELETE FROM memory_proposal_inverses WHERE proposal_id = ?", (proposal.id,))
    db.execute("UPDATE memory_proposals SET status = 'AUTO_APPLIED' WHERE id = ?", (proposal.id,))
    db.execute("INSERT INTO memory_proposal_inverses SELECT * FROM legacy_inverse")

    result = curator.undo_tier2_proposal(
        proposal.id,
        tenant_id=TENANT,
        project_id=PROJECT,
        actor=HUMAN,
    )

    assert result.proposal.status is ProposalAutomationStatus.REVERTED
    assert result.changed_memory_ids == (memory_id,)
    assert _item_row(db, memory_id) == item_before
    assert _evidence_ids(db, memory_id) == evidence_before


def test_undo_rolls_back_everything_on_failure(
    db: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    curator = _enabled(db)
    memory_id = _ingest(curator, "trusted fact to roll back")
    proposal = _reinforce_proposal(curator, db, memory_id)
    evidence_after_apply = _evidence_ids(db, memory_id)
    audit_before = _count(db, "audit_events")
    decisions_before = _count(db, "memory_proposal_decisions")

    original = curator._revert_tier2_inverses

    def fail_after_restore(repos: Any, **kwargs: Any) -> list[str]:
        original(repos, **kwargs)
        raise RuntimeError("forced undo failure")

    monkeypatch.setattr(curator, "_revert_tier2_inverses", fail_after_restore)

    with pytest.raises(RuntimeError, match="forced undo failure"):
        curator.undo_tier2_proposal(
            proposal.id,
            tenant_id=TENANT,
            project_id=PROJECT,
            actor=HUMAN,
        )

    assert _evidence_ids(db, memory_id) == evidence_after_apply
    assert _count(db, "audit_events") == audit_before
    assert _count(db, "memory_proposal_decisions") == decisions_before
    stored = db.execute(
        "SELECT status FROM memory_proposals WHERE id = ?", (proposal.id,)
    ).fetchone()
    assert stored is not None and str(stored[0]) == "AUTO_APPLIED"


def test_undo_refuses_after_veto_window_expires(db: sqlite3.Connection) -> None:
    clock = MutableClock(NOW)
    curator = _enabled(db, clock=clock, window=timedelta(minutes=5))
    memory_id = _ingest(curator, "trusted fact with a window")
    proposal = _reinforce_proposal(curator, db, memory_id)
    evidence_after_apply = _evidence_ids(db, memory_id)

    clock.set(NOW + timedelta(minutes=5))

    with pytest.raises(ProposalConflictError, match="veto window"):
        curator.undo_tier2_proposal(
            proposal.id,
            tenant_id=TENANT,
            project_id=PROJECT,
            actor=HUMAN,
        )

    assert _evidence_ids(db, memory_id) == evidence_after_apply
    stored = db.execute(
        "SELECT status FROM memory_proposals WHERE id = ?", (proposal.id,)
    ).fetchone()
    assert stored is not None and str(stored[0]) == "AUTO_APPLIED"
    assert all(row["action"] != "memory.proposal_reverted" for row in _audits(db))


def test_undo_per_project_veto_window_override_applies(db: sqlite3.Connection) -> None:
    clock = MutableClock(NOW)
    curator = _enabled(
        db,
        clock=clock,
        window=timedelta(minutes=10),
        overrides={(TENANT, PROJECT): timedelta(minutes=2)},
    )
    memory_id = _ingest(curator, "trusted fact with override")
    proposal = _reinforce_proposal(curator, db, memory_id)

    clock.set(NOW + timedelta(minutes=2))
    with pytest.raises(ProposalConflictError, match="veto window"):
        curator.undo_tier2_proposal(
            proposal.id,
            tenant_id=TENANT,
            project_id=PROJECT,
            actor=HUMAN,
        )


def test_undo_per_project_override_inside_and_past_limit(db: sqlite3.Connection) -> None:
    clock = MutableClock(NOW)
    curator = _enabled(
        db,
        clock=clock,
        window=timedelta(minutes=10),
        overrides={(TENANT, PROJECT): timedelta(minutes=2)},
    )
    first_memory_id = _ingest(
        curator, "trusted fact with override inside", key="first", session_id="session-1"
    )
    second_memory_id = _ingest(
        curator, "trusted fact with override past", key="second", session_id="session-2"
    )
    first = _reinforce_proposal(curator, db, first_memory_id, evidence_ref="ref-first")
    second = _reinforce_proposal(curator, db, second_memory_id, evidence_ref="ref-second")

    clock.set(NOW + timedelta(minutes=2) - timedelta(seconds=1))
    reverted = curator.undo_tier2_proposal(
        first.id,
        tenant_id=TENANT,
        project_id=PROJECT,
        actor=HUMAN,
    )
    assert reverted.proposal.status is ProposalAutomationStatus.REVERTED

    clock.set(NOW + timedelta(minutes=2) + timedelta(seconds=1))
    with pytest.raises(ProposalConflictError, match="veto window"):
        curator.undo_tier2_proposal(
            second.id,
            tenant_id=TENANT,
            project_id=PROJECT,
            actor=HUMAN,
        )


def test_undo_is_idempotent_per_deterministic_key(db: sqlite3.Connection) -> None:
    clock = MutableClock(NOW)
    curator = _enabled(db, clock=clock)
    memory_id = _ingest(curator, "trusted fact to undo twice")
    proposal = _reinforce_proposal(curator, db, memory_id)

    first = curator.undo_tier2_proposal(
        proposal.id,
        tenant_id=TENANT,
        project_id=PROJECT,
        actor=HUMAN,
    )
    counts = {
        table: _count(db, table)
        for table in (
            "memory_evidence",
            "memory_proposal_decisions",
            "audit_events",
            "memory_proposal_inverses",
        )
    }
    clock.set(NOW + timedelta(days=365))

    replay = curator.undo_tier2_proposal(
        proposal.id,
        tenant_id=TENANT,
        project_id=PROJECT,
        actor=HUMAN,
    )

    assert first.proposal.status is ProposalAutomationStatus.REVERTED
    assert replay.replayed is True
    assert replay.proposal.status is ProposalAutomationStatus.REVERTED
    assert replay.proposal.decided_at == NOW
    assert replay.proposal.decided_by == TIER2_SYSTEM_ACTOR
    assert replay.changed_memory_ids == first.changed_memory_ids
    for table, expected in counts.items():
        assert _count(db, table) == expected


def test_undo_of_already_reverted_proposal_is_refused_without_replay_record(
    db: sqlite3.Connection,
) -> None:
    clock = MutableClock(NOW)
    curator = _enabled(db, clock=clock)
    memory_id = _ingest(curator, "trusted fact already reverted")
    proposal = _reinforce_proposal(curator, db, memory_id)
    curator.undo_tier2_proposal(
        proposal.id,
        tenant_id=TENANT,
        project_id=PROJECT,
        actor=HUMAN,
    )
    db.execute(
        "DELETE FROM memory_proposal_decisions WHERE idempotency_key = ?",
        (tier2_undo_key(TENANT, PROJECT, proposal.id),),
    )
    counts_before = {
        table: _count(db, table)
        for table in ("memory_evidence", "memory_proposal_decisions", "audit_events")
    }

    with pytest.raises(ProposalConflictError, match="AUTO_APPLIED"):
        curator.undo_tier2_proposal(
            proposal.id,
            tenant_id=TENANT,
            project_id=PROJECT,
            actor=HUMAN,
        )

    for table, expected in counts_before.items():
        assert _count(db, table) == expected
    stored = db.execute(
        "SELECT status, decided_at, decided_by FROM memory_proposals WHERE id = ?",
        (proposal.id,),
    ).fetchone()
    assert stored is not None
    assert tuple(stored) == ("REVERTED", canonical_utc_text(NOW), TIER2_SYSTEM_ACTOR)


def test_undo_refuses_when_target_memory_changed_after_auto_apply(
    db: sqlite3.Connection,
) -> None:
    curator = _enabled(db)
    memory_id = _ingest(curator, "trusted fact that changes later")
    proposal = _reinforce_proposal(curator, db, memory_id)
    evidence_after_apply = _evidence_ids(db, memory_id)
    curator.deprecate(memory_id, actor="reviewer", reason="already superseded")
    item_after_change = _item_row(db, memory_id)

    with pytest.raises(ProposalStaleError):
        curator.undo_tier2_proposal(
            proposal.id,
            tenant_id=TENANT,
            project_id=PROJECT,
            actor=HUMAN,
        )

    assert _evidence_ids(db, memory_id) == evidence_after_apply
    assert _item_row(db, memory_id) == item_after_change
    stored = db.execute(
        "SELECT status FROM memory_proposals WHERE id = ?", (proposal.id,)
    ).fetchone()
    assert stored is not None and str(stored[0]) == "AUTO_APPLIED"


def test_undo_refuses_when_target_evidence_changed_after_auto_apply(
    db: sqlite3.Connection,
) -> None:
    curator = _enabled(db)
    memory_id = _ingest(curator, "trusted fact with later evidence", key="base")
    proposal = _reinforce_proposal(curator, db, memory_id)
    _ingest(
        curator,
        "trusted fact with later evidence",
        key="later",
        session_id="session-later",
        channel=IngestionChannel.TOOL_OUTPUT,
    )
    evidence_after_later = _evidence_ids(db, memory_id)

    with pytest.raises(ProposalStaleError):
        curator.undo_tier2_proposal(
            proposal.id,
            tenant_id=TENANT,
            project_id=PROJECT,
            actor=HUMAN,
        )

    assert _evidence_ids(db, memory_id) == evidence_after_later


def test_undo_refuses_when_proposal_is_not_auto_applied(db: sqlite3.Connection) -> None:
    curator = CuratorService(
        SqliteMemoryUnitOfWork(db),
        tier2_config=Tier2AutoApplyConfig.from_pairs([(TENANT, PROJECT)]),
        clock=MutableClock(NOW),
    )
    memory_id = _ingest(curator, "trusted fact pending")
    disabled = CuratorService(SqliteMemoryUnitOfWork(db), clock=MutableClock(NOW))
    proposal = _reinforce_proposal(disabled, db, memory_id)
    assert proposal.status is ProposalStatus.PENDING
    evidence_before = _evidence_ids(db, memory_id)

    with pytest.raises(ProposalConflictError, match="AUTO_APPLIED"):
        curator.undo_tier2_proposal(
            proposal.id,
            tenant_id=TENANT,
            project_id=PROJECT,
            actor=HUMAN,
        )

    assert _evidence_ids(db, memory_id) == evidence_before
    stored = db.execute(
        "SELECT status FROM memory_proposals WHERE id = ?", (proposal.id,)
    ).fetchone()
    assert stored is not None and str(stored[0]) == "PENDING"


def test_undo_refuses_the_system_actor_and_blank_actor(db: sqlite3.Connection) -> None:
    curator = _enabled(db)
    memory_id = _ingest(curator, "trusted fact system actor")
    proposal = _reinforce_proposal(curator, db, memory_id)
    evidence_after_apply = _evidence_ids(db, memory_id)

    for actor, match in ((TIER2_SYSTEM_ACTOR, "system actor"), ("   ", "human actor")):
        with pytest.raises(ProposalValidationError, match=match):
            curator.undo_tier2_proposal(
                proposal.id,
                tenant_id=TENANT,
                project_id=PROJECT,
                actor=actor,
            )

    assert _evidence_ids(db, memory_id) == evidence_after_apply
    stored = db.execute(
        "SELECT status FROM memory_proposals WHERE id = ?", (proposal.id,)
    ).fetchone()
    assert stored is not None and str(stored[0]) == "AUTO_APPLIED"


def test_undo_is_scoped_by_tenant_and_project(db: sqlite3.Connection) -> None:
    curator = _enabled(db)
    memory_id = _ingest(curator, "tenant scoped fact")
    proposal = _reinforce_proposal(curator, db, memory_id)
    evidence_after_apply = _evidence_ids(db, memory_id)

    for tenant_id, project_id in (("tenant-b", PROJECT), (TENANT, "proj-2")):
        with pytest.raises(ProposalNotFoundError):
            curator.undo_tier2_proposal(
                proposal.id,
                tenant_id=tenant_id,
                project_id=project_id,
                actor=HUMAN,
            )

    assert _evidence_ids(db, memory_id) == evidence_after_apply
    stored = db.execute(
        "SELECT status FROM memory_proposals WHERE id = ?", (proposal.id,)
    ).fetchone()
    assert stored is not None and str(stored[0]) == "AUTO_APPLIED"


def test_undo_refuses_when_inverse_rows_are_missing(db: sqlite3.Connection) -> None:
    curator = _enabled(db)
    memory_id = _ingest(curator, "trusted fact without inverses")
    proposal = _reinforce_proposal(curator, db, memory_id)
    evidence_after_apply = _evidence_ids(db, memory_id)
    db.execute("UPDATE memory_proposals SET status = 'REJECTED' WHERE id = ?", (proposal.id,))
    db.execute("DELETE FROM memory_proposal_inverses WHERE proposal_id = ?", (proposal.id,))
    db.execute("UPDATE memory_proposals SET status = 'AUTO_APPLIED' WHERE id = ?", (proposal.id,))

    with pytest.raises(ProposalConflictError, match="inverse"):
        curator.undo_tier2_proposal(
            proposal.id,
            tenant_id=TENANT,
            project_id=PROJECT,
            actor=HUMAN,
        )

    assert _evidence_ids(db, memory_id) == evidence_after_apply
    stored = db.execute(
        "SELECT status FROM memory_proposals WHERE id = ?", (proposal.id,)
    ).fetchone()
    assert stored is not None and str(stored[0]) == "AUTO_APPLIED"


def test_auto_apply_reclassifies_current_evidence_and_keeps_pending(
    db: sqlite3.Connection,
) -> None:
    disabled = CuratorService(SqliteMemoryUnitOfWork(db), clock=MutableClock(NOW))
    memory_id = _ingest(disabled, "fact whose evidence changes", key="initial")
    proposal = _reinforce_proposal(disabled, db, memory_id)
    assert proposal.tier is ProposalTier.TIER_2
    assert proposal.status is ProposalStatus.PENDING
    _ingest(
        disabled,
        "fact whose evidence changes",
        key="untrusted-extra",
        session_id="session-untrusted",
        channel=IngestionChannel.TOOL_OUTPUT,
    )
    evidence_before = _evidence_ids(db, memory_id)
    events_before = _count(db, "memory_events")

    enabled = _enabled(db)
    with pytest.raises(ProposalConflictError, match="no longer classifies"):
        enabled.auto_apply_tier2_proposal(
            proposal.id,
            tenant_id=TENANT,
            project_id=PROJECT,
        )

    assert _evidence_ids(db, memory_id) == evidence_before
    assert _count(db, "memory_events") == events_before
    assert _count(db, "memory_proposal_inverses") == 0
    stored = db.execute(
        "SELECT status FROM memory_proposals WHERE id = ?", (proposal.id,)
    ).fetchone()
    assert stored is not None and str(stored[0]) == "PENDING"


def test_create_proposal_reclassification_flip_leaves_pending(
    db: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    curator = _enabled(db)
    memory_id = _ingest(curator, "trusted fact with changing classification")
    evidence_before = _evidence_ids(db, memory_id)
    tiers = iter((ProposalTier.TIER_2, ProposalTier.TIER_3))
    calls: list[ProposalTier] = []

    def classify(*args: object, **kwargs: object) -> ProposalTier:
        tier = next(tiers)
        calls.append(tier)
        return tier

    monkeypatch.setattr(service_module, "classify_proposal_tier", classify)

    proposal = _reinforce_proposal(curator, db, memory_id)

    assert calls == [ProposalTier.TIER_2, ProposalTier.TIER_3]
    assert proposal.status is ProposalStatus.PENDING
    assert _evidence_ids(db, memory_id) == evidence_before
    assert _count(db, "memory_proposal_inverses") == 0
    assert _count(db, "memory_proposal_decisions") == 0
    assert _count(db, "memory_events", where="WHERE event_type = 'MEMORY_REINFORCED'") == 0


def test_classifier_failure_logs_warning_with_error_type_only(
    db: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    curator = _enabled(db)
    memory_id = _ingest(curator, "trusted fact whose classifier fails")

    def fail(*args: object, **kwargs: object) -> ProposalTier:
        raise RuntimeError("sensitive classifier detail")

    monkeypatch.setattr(service_module, "classify_proposal_tier", fail)

    with structlog.testing.capture_logs() as logs:
        proposal = _reinforce_proposal(curator, db, memory_id)

    assert proposal.tier is ProposalTier.TIER_3
    assert proposal.status is ProposalStatus.PENDING
    warnings = [
        entry for entry in logs if entry.get("event") == "proposal.tier_classification_failed"
    ]
    assert len(warnings) == 1
    assert warnings[0]["log_level"] == "warning"
    assert warnings[0]["error_type"] == "RuntimeError"
    assert "sensitive classifier detail" not in repr(logs)
    assert "trusted fact whose classifier fails" not in repr(logs)


def test_pure_classifier_failure_logs_warning_with_error_type_only() -> None:
    with structlog.testing.capture_logs() as logs:
        tier = classify_proposal_tier(
            object(),  # type: ignore[arg-type]
            evidence=[TierEvidence(memory_id="m", source_trust="USER", origin="s")],
            memories={"m": TierMemory(memory_id="m", kind="fact", source_trust="USER")},
        )

    assert tier is ProposalTier.TIER_3
    warnings = [
        entry for entry in logs if entry.get("event") == "proposal.tier_classification_failed"
    ]
    assert len(warnings) == 1
    assert warnings[0]["error_type"] == "TypeError"


@pytest.mark.parametrize("kind", [MemoryKind.DECISION, MemoryKind.PREFERENCE])
def test_decision_and_preference_stay_tier_3_in_service(
    db: sqlite3.Connection, kind: MemoryKind
) -> None:
    curator = _enabled(db)
    content = f"protected {kind.value} memory"
    memory_id = _ingest(curator, content, key="first", session_id="session-1", kind=kind)
    curator.promote(memory_id, actor="reviewer")
    _ingest(
        curator,
        content,
        key="second",
        session_id="session-2",
        kind=kind,
    )
    evidence_before = _evidence_ids(db, memory_id)
    assert len(evidence_before) >= 2

    proposal = _reinforce_proposal(curator, db, memory_id)

    assert proposal.tier is ProposalTier.TIER_3
    assert proposal.status is ProposalStatus.PENDING
    assert _evidence_ids(db, memory_id) == evidence_before
    assert _count(db, "memory_proposal_inverses") == 0
    assert _count(db, "memory_proposal_decisions") == 0


def test_veto_window_config_has_default_bounds_and_per_project_override() -> None:
    default = Tier2AutoApplyConfig()
    assert timedelta(hours=24) == DEFAULT_VETO_WINDOW
    assert default.veto_window_for(TENANT, PROJECT) == DEFAULT_VETO_WINDOW
    assert default.enabled_for(TENANT, PROJECT) is False

    configured = Tier2AutoApplyConfig.from_pairs(
        [(TENANT, PROJECT)],
        veto_window=timedelta(minutes=10),
        veto_windows={(TENANT, PROJECT): timedelta(minutes=2)},
    )
    assert configured.veto_window_for(TENANT, PROJECT) == timedelta(minutes=2)
    assert configured.veto_window_for(TENANT, "proj-2") == timedelta(minutes=10)

    with pytest.raises(ValueError):
        Tier2AutoApplyConfig(veto_window=MIN_VETO_WINDOW - timedelta(seconds=1))
    with pytest.raises(ValueError):
        Tier2AutoApplyConfig(veto_window=MAX_VETO_WINDOW + timedelta(seconds=1))
    with pytest.raises(ValueError):
        Tier2AutoApplyConfig(
            veto_windows={(TENANT, PROJECT): MIN_VETO_WINDOW - timedelta(seconds=1)}
        )
    with pytest.raises(ValueError):
        Tier2AutoApplyConfig(veto_windows={("", PROJECT): MIN_VETO_WINDOW})


def test_auto_apply_stores_clock_time_used_by_undo_window(db: sqlite3.Connection) -> None:
    clock = MutableClock(NOW)
    curator = _enabled(db, clock=clock)
    memory_id = _ingest(curator, "clocked fact")
    proposal = _reinforce_proposal(curator, db, memory_id)

    stored = db.execute(
        "SELECT decided_at FROM memory_proposals WHERE id = ?", (proposal.id,)
    ).fetchone()
    assert stored is not None
    assert str(stored[0]) == canonical_utc_text(NOW)

    clock.set(NOW + DEFAULT_VETO_WINDOW - timedelta(seconds=1))
    result = curator.undo_tier2_proposal(
        proposal.id,
        tenant_id=TENANT,
        project_id=PROJECT,
        actor=HUMAN,
    )
    assert result.proposal.status is ProposalAutomationStatus.REVERTED
    assert result.proposal.decided_at == NOW
    assert result.proposal.decided_by == TIER2_SYSTEM_ACTOR


def test_reverted_proposal_no_longer_appears_in_the_tier2_digest(
    db: sqlite3.Connection,
) -> None:
    clock = MutableClock(NOW)
    curator = _enabled(db, clock=clock)
    memory_id = _ingest(curator, "trusted fact leaving digest")
    proposal = _reinforce_proposal(curator, db, memory_id)
    assert [
        entry.proposal_id
        for entry in curator.list_tier2_digest(tenant_id=TENANT, project_id=PROJECT).entries
    ] == [proposal.id]

    curator.undo_tier2_proposal(
        proposal.id,
        tenant_id=TENANT,
        project_id=PROJECT,
        actor=HUMAN,
    )

    assert curator.list_tier2_digest(tenant_id=TENANT, project_id=PROJECT).entries == ()


@pytest.mark.parametrize("changed_reference", ["artifact-session-1", "artifact-extra"])
def test_undo_refuses_when_evidence_trust_changed_after_auto_apply(
    db: sqlite3.Connection, changed_reference: str
) -> None:
    curator = _enabled(db)
    memory_id = _ingest(
        curator,
        "trusted fact with inherited trust",
        channel=IngestionChannel.CLI,
    )
    proposal = _reinforce_proposal(curator, db, memory_id)
    assert proposal.status is ProposalAutomationStatus.AUTO_APPLIED
    db.execute(
        "UPDATE memory_evidence SET source_trust = 'UNTRUSTED' "
        "WHERE memory_id = ? AND reference = ?",
        (memory_id, changed_reference),
    )
    evidence_after_change = _evidence_ids(db, memory_id)

    with pytest.raises(ProposalStaleError):
        curator.undo_tier2_proposal(
            proposal.id,
            tenant_id=TENANT,
            project_id=PROJECT,
            actor=HUMAN,
        )

    assert _evidence_ids(db, memory_id) == evidence_after_change
    stored = db.execute(
        "SELECT status FROM memory_proposals WHERE id = ?", (proposal.id,)
    ).fetchone()
    assert stored is not None and str(stored[0]) == "AUTO_APPLIED"
