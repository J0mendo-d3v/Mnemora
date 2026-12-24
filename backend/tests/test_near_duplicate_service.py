"""Service-level S7 near-duplicate and conflict detection tests."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from mnemora.curator.relations import (
    MAX_RELATION_PROPOSALS,
    RELATION_DETECTOR_ACTOR,
)
from mnemora.curator.service import CuratorService
from mnemora.infra.sqlite.connection import connect
from mnemora.infra.sqlite.memory_uow import SqliteMemoryUnitOfWork
from mnemora.infra.sqlite.migrations import apply_migrations
from mnemora.ingestion.gateway import IngestionGateway
from mnemora.ingestion.observation import Observation
from mnemora.memory.authorization import issue_memory_write_capability
from mnemora.memory.entities import MemoryItem, MemoryVersion
from mnemora.memory.enums import (
    Confidence,
    IngestionChannel,
    MemoryKind,
    MemoryState,
    MemoryType,
)
from mnemora.memory.normalization import content_hash
from mnemora.proposals.enums import ProposalOrigin, ProposalStatus, ProposalTier

NOW = datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)
SECRET = "sk-abcdefghijklmnopqrstuvwx"


class _FakeSemantic:
    def __init__(self, links: dict[str, tuple[str, ...]] | None = None) -> None:
        self.links = links or {}
        self.calls: list[tuple[str, str, str, int]] = []

    def candidate_memory_ids(
        self,
        *,
        tenant_id: str,
        project_id: str,
        text: str,
        limit: int,
    ) -> tuple[str, ...]:
        self.calls.append((tenant_id, project_id, text, limit))
        return self.links.get(text, ())


@pytest.fixture
def connection(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    conn = connect(tmp_path / "near-duplicate.db", busy_timeout_ms=1000)
    apply_migrations(conn)
    try:
        yield conn
    finally:
        conn.close()


def _observation(
    content: str,
    *,
    key: str,
    observed_at: datetime = NOW,
    project_id: str = "proj-1",
    tenant_id: str = "default",
    topic_key: str | None = None,
) -> Observation:
    return Observation(
        tenant_id=tenant_id,
        project_id=project_id,
        memory_type=MemoryType.PROJECT_MEMORY,
        content=content,
        actor="developer",
        session_id="session-1",
        harness="pi",
        timestamp=observed_at,
        event_type="observation",
        confidence=Confidence.HIGH,
        source_type="session",
        artifact_ref=f"artifact-{key}",
        evidence_refs=(f"artifact-{key}",),
        evidence_type="artifact",
        idempotency_key=key,
        kind=MemoryKind.FACT,
        topic_key=topic_key,
    )


def _ingest(
    curator: CuratorService,
    content: str,
    *,
    key: str,
    observed_at: datetime = NOW,
    project_id: str = "proj-1",
    tenant_id: str = "default",
    topic_key: str | None = None,
) -> str:
    result = IngestionGateway(curator).ingest(
        _observation(
            content,
            key=key,
            observed_at=observed_at,
            project_id=project_id,
            tenant_id=tenant_id,
            topic_key=topic_key,
        ),
        channel=IngestionChannel.AGENT_ADAPTER,
    )
    return result.memory_id


def _counts(connection: sqlite3.Connection) -> dict[str, int]:
    tables = (
        "memory_items",
        "memory_versions",
        "memory_sources",
        "memory_evidence",
        "memory_events",
        "memory_proposals",
        "memory_proposal_decisions",
        "memory_proposal_inverses",
        "audit_events",
    )
    return {
        table: int(connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])
        for table in tables
    }


def _insert_legacy(connection: sqlite3.Connection, content: str, *, key: str) -> str:
    capability = issue_memory_write_capability()
    with SqliteMemoryUnitOfWork(connection).transaction(capability) as repos:
        item = MemoryItem(
            tenant_id="default",
            project_id="proj-1",
            memory_type=MemoryType.PROJECT_MEMORY,
            state=MemoryState.CANDIDATE,
            confidence=Confidence.HIGH,
            content_hash=content_hash(content),
            created_at=NOW + timedelta(seconds=int(key[-1])),
            updated_at=NOW + timedelta(seconds=int(key[-1])),
        )
        repos.items.add(item)
        version = MemoryVersion(
            tenant_id="default",
            project_id="proj-1",
            memory_id=item.id,
            version_number=1,
            content=content,
            content_hash=item.content_hash,
            actor="developer",
            created_at=item.created_at,
        )
        repos.versions.add(version)
        repos.items.update(item.model_copy(update={"current_version_id": version.id}))
        return item.id


def test_detection_creates_only_pending_tier3_relation_proposals(
    connection: sqlite3.Connection,
) -> None:
    curator = CuratorService(SqliteMemoryUnitOfWork(connection))
    first = _ingest(curator, "PostgreSQL 16 con pgvector", key="dup-1")
    second = _ingest(
        curator,
        "PostgreSQL 16 con pgvector,",
        key="dup-2",
        observed_at=NOW + timedelta(minutes=1),
    )
    before = _counts(connection)

    proposals = curator.detect_relations(tenant_id="default", project_id="proj-1")

    assert len(proposals) == 1
    proposal = proposals[0]
    assert proposal.status is ProposalStatus.PENDING
    assert proposal.tier is ProposalTier.TIER_3
    assert proposal.origin is ProposalOrigin.REFLECT
    assert proposal.decided_at is None and proposal.decided_by is None
    assert len(proposal.operations) == 1
    operation = proposal.operations[0]
    assert operation.op == "merge"
    assert "same, replaces, or different" in proposal.summary
    assert "suggested: same" in proposal.summary
    assert "1.00" in proposal.summary
    assert first in proposal.summary and second in proposal.summary
    assert set(proposal.base_versions) == {first, second}
    after = _counts(connection)
    assert after["memory_proposals"] == before["memory_proposals"] + 1
    assert after["audit_events"] == before["audit_events"] + 1
    for table in (
        "memory_items",
        "memory_versions",
        "memory_sources",
        "memory_evidence",
        "memory_events",
        "memory_proposal_decisions",
        "memory_proposal_inverses",
    ):
        assert after[table] == before[table]
    states = {
        str(row["id"]): str(row["state"])
        for row in connection.execute("SELECT id, state FROM memory_items").fetchall()
    }
    assert states == {first: "CANDIDATE", second: "CANDIDATE"}
    audit = connection.execute(
        "SELECT action, actor, payload FROM audit_events ORDER BY created_at, id"
    ).fetchone()
    assert audit is not None
    assert audit["action"] == "memory.proposal_created"
    assert audit["actor"] == RELATION_DETECTOR_ACTOR
    assert json.loads(str(audit["payload"]))["origin"] == "reflect"


@pytest.mark.parametrize(
    ("older_text", "newer_text"),
    [
        (
            "timeout de la conexión es de 2 segundos",
            "timeout de la conexión es de 10 segundos",
        ),
        (
            "la base de datos actual es PostgreSQL",
            "la base de datos actual es MySQL",
        ),
        (
            "usar mongodb en producción",
            "no usar mongodb en producción",
        ),
    ],
)
def test_detection_suggests_replaces_with_existing_replacement(
    connection: sqlite3.Connection,
    older_text: str,
    newer_text: str,
) -> None:
    curator = CuratorService(SqliteMemoryUnitOfWork(connection))
    older = _ingest(curator, older_text, key="older")
    newer = _ingest(
        curator,
        newer_text,
        key="newer",
        observed_at=NOW + timedelta(minutes=1),
    )

    proposals = curator.detect_relations(tenant_id="default", project_id="proj-1")

    assert len(proposals) == 1
    proposal = proposals[0]
    assert "suggested: replaces" in proposal.summary
    operation = proposal.operations[0]
    assert operation.op == "supersede"
    assert operation.memory_id == older
    assert operation.replacement_memory_id == newer
    newer_version = connection.execute(
        "SELECT current_version_id FROM memory_items WHERE id = ?", (newer,)
    ).fetchone()[0]
    assert operation.replacement_version_id == newer_version
    assert set(proposal.base_versions) == {older, newer}
    assert "same, replaces, or different" in operation.reason


def test_same_topic_key_always_asks_even_for_short_or_repetitive_texts(
    connection: sqlite3.Connection,
) -> None:
    curator = CuratorService(SqliteMemoryUnitOfWork(connection))
    _ingest(curator, "uno", key="topic-1", topic_key="database")
    _ingest(
        curator,
        "dos",
        key="topic-2",
        observed_at=NOW + timedelta(minutes=1),
        topic_key="database",
    )

    proposals = curator.detect_relations(tenant_id="default", project_id="proj-1")

    assert len(proposals) == 1
    proposal = proposals[0]
    assert "same_topic_key=true" in proposal.summary
    assert proposal.tier is ProposalTier.TIER_3


def test_below_threshold_pairs_do_not_create_proposals(
    connection: sqlite3.Connection,
) -> None:
    curator = CuratorService(SqliteMemoryUnitOfWork(connection))
    _ingest(curator, "base de datos PostgreSQL", key="low-1")
    _ingest(
        curator,
        "base de datos MySQL",
        key="low-2",
        observed_at=NOW + timedelta(minutes=1),
    )
    _ingest(curator, "ok", key="short-1")
    _ingest(
        curator,
        "abcabcabcabc",
        key="repeat-1",
        observed_at=NOW + timedelta(minutes=1),
    )

    assert curator.detect_relations(tenant_id="default", project_id="proj-1") == ()


def test_detection_is_idempotent_and_skips_already_proposed_pairs(
    connection: sqlite3.Connection,
) -> None:
    curator = CuratorService(SqliteMemoryUnitOfWork(connection))
    _ingest(curator, "PostgreSQL 16 con pgvector", key="idem-1")
    _ingest(
        curator,
        "PostgreSQL 16 con pgvector,",
        key="idem-2",
        observed_at=NOW + timedelta(minutes=1),
    )

    first = curator.detect_relations(tenant_id="default", project_id="proj-1")
    counts_after_first = _counts(connection)
    second = curator.detect_relations(tenant_id="default", project_id="proj-1")

    assert len(first) == 1
    assert second == ()
    assert _counts(connection) == counts_after_first

    rejected = curator.reject_proposal(
        first[0].id,
        tenant_id="default",
        project_id="proj-1",
        actor="reviewer",
        idempotency_key="reject-relation",
        reason="different facts",
    )
    assert rejected.proposal.status is ProposalStatus.REJECTED
    assert curator.detect_relations(tenant_id="default", project_id="proj-1") == ()


def test_detection_is_scoped_by_tenant_and_project(
    connection: sqlite3.Connection,
) -> None:
    curator = CuratorService(SqliteMemoryUnitOfWork(connection))
    own_1 = _ingest(curator, "PostgreSQL 16 con pgvector", key="own-1")
    own_2 = _ingest(
        curator,
        "PostgreSQL 16 con pgvector,",
        key="own-2",
        observed_at=NOW + timedelta(minutes=1),
    )
    other_1 = _ingest(
        curator,
        "PostgreSQL 16 con pgvector",
        key="other-p",
        project_id="proj-2",
    )
    other_2 = _ingest(
        curator,
        "PostgreSQL 16 con pgvector,",
        key="other-p2",
        project_id="proj-2",
        observed_at=NOW + timedelta(minutes=1),
    )
    tenant_1 = _ingest(
        curator,
        "PostgreSQL 16 con pgvector",
        key="other-t",
        tenant_id="tenant-b",
    )
    tenant_2 = _ingest(
        curator,
        "PostgreSQL 16 con pgvector,",
        key="other-t2",
        tenant_id="tenant-b",
        observed_at=NOW + timedelta(minutes=1),
    )

    proposals = curator.detect_relations(tenant_id="default", project_id="proj-1")

    assert len(proposals) == 1
    assert set(proposals[0].base_versions) == {own_1, own_2}
    all_proposals = connection.execute(
        "SELECT project_id, tenant_id FROM memory_proposals"
    ).fetchall()
    assert [tuple(row) for row in all_proposals] == [("proj-1", "default")]
    scoped = curator.detect_relations(tenant_id="default", project_id="proj-2")
    assert len(scoped) == 1
    assert set(scoped[0].base_versions) == {other_1, other_2}
    assert other_1 not in proposals[0].base_versions
    assert tenant_1 not in {**proposals[0].base_versions, **scoped[0].base_versions}
    assert tenant_2 not in {**proposals[0].base_versions, **scoped[0].base_versions}


def test_detection_is_bounded_per_run(connection: sqlite3.Connection) -> None:
    curator = CuratorService(SqliteMemoryUnitOfWork(connection))
    marks = [",", ";", ":", ".", "!", "?", " -"]
    for index, mark in enumerate(marks):
        _ingest(
            curator,
            f"PostgreSQL 16 con pgvector{mark}",
            key=f"bound-{index}",
            observed_at=NOW + timedelta(seconds=index),
        )

    first = curator.detect_relations(tenant_id="default", project_id="proj-1")
    second = curator.detect_relations(tenant_id="default", project_id="proj-1")

    assert len(first) == MAX_RELATION_PROPOSALS
    assert len(second) == 1
    assert (
        int(connection.execute("SELECT COUNT(*) FROM memory_proposals").fetchone()[0])
        == len(marks) * (len(marks) - 1) // 2
    )


def test_semantic_candidates_are_added_when_embeddings_are_active(
    connection: sqlite3.Connection,
) -> None:
    curator = CuratorService(SqliteMemoryUnitOfWork(connection))
    first_text = "las migraciones se ejecutan en una transacción"
    second_text = "el servidor escucha solo en la interfaz local"
    first = _ingest(curator, first_text, key="sem-1")
    second = _ingest(
        curator,
        second_text,
        key="sem-2",
        observed_at=NOW + timedelta(minutes=1),
    )
    assert (
        CuratorService(SqliteMemoryUnitOfWork(connection)).detect_relations(
            tenant_id="default", project_id="proj-1"
        )
        == ()
    )

    semantic = _FakeSemantic({first_text: (second,)})
    service = CuratorService(
        SqliteMemoryUnitOfWork(connection),
        semantic_relations=semantic,
    )
    proposals = service.detect_relations(tenant_id="default", project_id="proj-1")

    assert len(proposals) == 1
    assert "semantic=true" in proposals[0].summary
    assert set(proposals[0].base_versions) == {first, second}
    assert semantic.calls and semantic.calls[0][:2] == ("default", "proj-1")


def test_detection_redacts_secret_like_text_in_proposal_free_text(
    connection: sqlite3.Connection,
) -> None:
    curator = CuratorService(SqliteMemoryUnitOfWork(connection))
    _insert_legacy(
        connection,
        f"timeout de la conexión es de 2 segundos {SECRET}",
        key="secret-1",
    )
    _insert_legacy(
        connection,
        f"timeout de la conexión es de 10 segundos {SECRET}",
        key="secret-2",
    )

    proposals = curator.detect_relations(tenant_id="default", project_id="proj-1")

    assert len(proposals) == 1
    proposal = proposals[0]
    serialized = json.dumps(proposal.model_dump(mode="json"))
    assert SECRET not in serialized
    assert "[REDACTED]" in proposal.summary
    assert SECRET not in proposal.operations[0].reason
    content = str(proposal.operations[0].content)
    assert "[REDACTED]" in content
    assert SECRET not in content


def test_relation_proposals_never_auto_apply_even_when_tier2_is_enabled(
    connection: sqlite3.Connection,
) -> None:
    curator = CuratorService(SqliteMemoryUnitOfWork(connection))
    _ingest(curator, "PostgreSQL 16 con pgvector", key="tier-1")
    _ingest(
        curator,
        "PostgreSQL 16 con pgvector,",
        key="tier-2",
        observed_at=NOW + timedelta(minutes=1),
    )
    curator.set_tier2_config(
        tenant_id="default",
        project_id="proj-1",
        enabled=True,
        veto_window=timedelta(hours=1),
        actor="reviewer",
    )
    before = _counts(connection)

    proposals = curator.detect_relations(tenant_id="default", project_id="proj-1")

    assert len(proposals) == 1
    proposal = proposals[0]
    assert proposal.status is ProposalStatus.PENDING
    assert proposal.tier is ProposalTier.TIER_3
    after = _counts(connection)
    assert after["memory_proposals"] == before["memory_proposals"] + 1
    assert after["memory_proposal_decisions"] == before["memory_proposal_decisions"]
    assert after["memory_proposal_inverses"] == before["memory_proposal_inverses"]
    assert after["memory_items"] == before["memory_items"]


def test_validate_scope_rejects_blank_tenant_or_project(
    connection: sqlite3.Connection,
) -> None:
    curator = CuratorService(SqliteMemoryUnitOfWork(connection))
    from mnemora.proposals.errors import ProposalValidationError

    for tenant_id, project_id in (("", "proj-1"), ("default", "   ")):
        with pytest.raises(ProposalValidationError):
            curator.detect_relations(tenant_id=tenant_id, project_id=project_id)
    assert _counts(connection)["memory_proposals"] == 0
