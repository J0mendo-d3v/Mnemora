"""Tests for server-assigned source trust and the inverse ledger (T20a, S16)."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from memory_api_support import payload
from mnemora.api import create_app
from mnemora.config.settings import Settings
from mnemora.curator.service import CuratorService
from mnemora.infra.sqlite.connection import connect
from mnemora.infra.sqlite.memory_repository import (
    SqliteMemoryEvidenceRepository,
    SqliteMemoryItemRepository,
)
from mnemora.infra.sqlite.memory_uow import SqliteMemoryUnitOfWork
from mnemora.infra.sqlite.migrations import apply_migrations
from mnemora.ingestion.gateway import IngestionGateway
from mnemora.ingestion.observation import Observation
from mnemora.ingestion.trust import source_trust_for_channel
from mnemora.memory.authorization import issue_memory_write_capability
from mnemora.memory.enums import (
    Confidence,
    IngestionChannel,
    MemoryType,
    SourceTrust,
)
from mnemora.proposals.enums import ProposalOrigin
from mnemora.proposals.models import CreateOperation, ProposalInverse, ReinforceOperation

NOW = datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)
CAPABILITY = issue_memory_write_capability()


@pytest.fixture
def connection(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    connection = connect(tmp_path / "source-trust.db", busy_timeout_ms=1000)
    apply_migrations(connection)
    try:
        yield connection
    finally:
        connection.close()


@pytest.fixture
def gateway(connection: sqlite3.Connection) -> IngestionGateway:
    return IngestionGateway(CuratorService(SqliteMemoryUnitOfWork(connection)))


@pytest.fixture
def client(tmp_settings: Settings) -> Iterator[TestClient]:
    app = create_app(tmp_settings)
    with TestClient(app, base_url="http://127.0.0.1") as test_client:
        yield test_client


def _observation(content: str, *, key: str = "key-1") -> Observation:
    return Observation(
        tenant_id="default",
        project_id="proj-1",
        memory_type=MemoryType.PROJECT_MEMORY,
        content=content,
        actor="developer",
        session_id="session-1",
        harness="pi",
        timestamp=NOW,
        event_type="observation",
        confidence=Confidence.HIGH,
        source_type="session",
        artifact_ref="artifact-1",
        evidence_refs=("artifact-1",),
        evidence_type="artifact",
        idempotency_key=key,
    )


@pytest.mark.parametrize(
    ("channel", "expected"),
    [
        (IngestionChannel.HUMAN, SourceTrust.USER),
        (IngestionChannel.CLI, SourceTrust.USER),
        (IngestionChannel.CONSOLE, SourceTrust.USER),
        (IngestionChannel.AGENT_TOOL, SourceTrust.AGENT),
        (IngestionChannel.AGENT_ADAPTER, SourceTrust.AGENT),
        (IngestionChannel.TOOL_OUTPUT, SourceTrust.UNTRUSTED),
        (IngestionChannel.WEB, SourceTrust.UNTRUSTED),
        (IngestionChannel.UNKNOWN, SourceTrust.UNTRUSTED),
    ],
)
def test_each_ingestion_channel_maps_to_server_assigned_source_trust(
    connection: sqlite3.Connection,
    gateway: IngestionGateway,
    channel: IngestionChannel,
    expected: SourceTrust,
) -> None:
    result = gateway.ingest(_observation(f"fact from {channel.value}"), channel=channel)

    assert source_trust_for_channel(channel) is expected
    item = SqliteMemoryItemRepository(connection).get(result.memory_id)
    assert item is not None
    assert item.source_trust is expected
    evidence = SqliteMemoryEvidenceRepository(connection).list_for_memory(result.memory_id)
    assert evidence
    assert {row.source_trust for row in evidence} == {expected}
    stored = connection.execute(
        "SELECT source_trust FROM memory_items WHERE id = ?", (result.memory_id,)
    ).fetchone()
    assert stored is not None and str(stored[0]) == expected.value


def test_unknown_or_invalid_channel_is_untrusted() -> None:
    assert source_trust_for_channel(None) is SourceTrust.UNTRUSTED
    assert source_trust_for_channel("not-a-channel") is SourceTrust.UNTRUSTED


def test_client_supplied_trust_is_ignored_and_server_assigns_trust(
    client: TestClient, tmp_settings: Settings
) -> None:
    assert "source_trust" not in Observation.model_fields
    body = payload(
        content="Server assigned trust",
        source_trust="USER",
    )

    response = client.post("/v1/memory/ingest", json=body)

    assert response.status_code == 201, response.text
    memory_id = str(response.json()["memory_id"])
    conn = connect(tmp_settings.database_path, busy_timeout_ms=1000)
    try:
        item = SqliteMemoryItemRepository(conn).get(memory_id)
        evidence = SqliteMemoryEvidenceRepository(conn).list_for_memory(memory_id)
    finally:
        conn.close()
    assert item is not None and item.source_trust is SourceTrust.AGENT
    assert evidence and {row.source_trust for row in evidence} == {SourceTrust.AGENT}


def test_client_supplied_invalid_trust_is_ignored(
    client: TestClient, tmp_settings: Settings
) -> None:
    response = client.post(
        "/v1/memory/ingest",
        json=payload(
            content="Invalid client trust",
            idempotency_key="key-bad",
            source_trust="ROOT",
        ),
    )

    assert response.status_code == 201, response.text
    memory_id = str(response.json()["memory_id"])
    conn = connect(tmp_settings.database_path, busy_timeout_ms=1000)
    try:
        item = SqliteMemoryItemRepository(conn).get(memory_id)
        evidence = SqliteMemoryEvidenceRepository(conn).list_for_memory(memory_id)
    finally:
        conn.close()
    assert item is not None and item.source_trust is SourceTrust.AGENT
    assert evidence and {row.source_trust for row in evidence} == {SourceTrust.AGENT}


def test_client_supplied_proposal_tier_is_rejected(client: TestClient) -> None:
    body: dict[str, object] = {
        "project_id": "proj-1",
        "summary": "tiered proposal",
        "actor": "agent-1",
        "operations": [{"op": "create", "content": "new fact"}],
        "tier": 2,
    }

    response = client.post("/v1/memory/proposals", json=body)

    assert response.status_code == 422, response.text


def test_proposal_inverse_repository_enforces_tenant_isolation(
    connection: sqlite3.Connection,
) -> None:
    connection.execute(
        """
        INSERT INTO memory_items (
            id, tenant_id, project_id, memory_type, state, confidence, content_hash,
            current_version_id, created_at, updated_at, kind
        ) VALUES (
            'memory-a', 'tenant-a', 'proj-1', 'PROJECT_MEMORY', 'ACTIVE', 'HIGH',
            'hash-a', NULL, '2026-01-01T00:00:00.000000+00:00',
            '2026-01-01T00:00:00.000000+00:00', 'fact'
        )
        """
    )
    connection.execute(
        """
        INSERT INTO memory_items (
            id, tenant_id, project_id, memory_type, state, confidence, content_hash,
            current_version_id, created_at, updated_at, kind
        ) VALUES (
            'memory-b', 'tenant-b', 'proj-1', 'PROJECT_MEMORY', 'ACTIVE', 'HIGH',
            'hash-b', NULL, '2026-01-01T00:00:00.000000+00:00',
            '2026-01-01T00:00:00.000000+00:00', 'fact'
        )
        """
    )
    connection.execute(
        """
        INSERT INTO memory_proposals (
            id, tenant_id, project_id, origin, status, summary, operations,
            base_versions, created_at
        ) VALUES (
            'proposal-a', 'tenant-a', 'proj-1', 'agent', 'PENDING', 'summary',
            '[]', '{}', '2026-01-01T00:00:00.000000+00:00'
        )
        """
    )
    connection.execute(
        """
        INSERT INTO memory_proposals (
            id, tenant_id, project_id, origin, status, summary, operations,
            base_versions, created_at
        ) VALUES (
            'proposal-b', 'tenant-b', 'proj-1', 'agent', 'PENDING', 'summary',
            '[]', '{}', '2026-01-01T00:00:00.000000+00:00'
        )
        """
    )
    inverse = ProposalInverse(
        id="inverse-a",
        tenant_id="tenant-a",
        project_id="proj-1",
        proposal_id="proposal-a",
        operation_index=0,
        operation_name="reinforce",
        memory_id="memory-a",
        before_snapshot={"state": "ACTIVE"},
        created_at=NOW,
    )
    with SqliteMemoryUnitOfWork(connection).transaction(CAPABILITY) as repos:
        repos.proposal_inverses.add(inverse)
        assert (
            repos.proposal_inverses.list_for_proposal(
                tenant_id="tenant-b", project_id="proj-1", proposal_id="proposal-a"
            )
            == []
        )
        assert (
            repos.proposal_inverses.list_for_memory(
                tenant_id="tenant-b", project_id="proj-1", memory_id="memory-a"
            )
            == []
        )
        assert (
            repos.proposal_inverses.list_for_proposal(
                tenant_id="tenant-a", project_id="proj-2", proposal_id="proposal-a"
            )
            == []
        )
        assert repos.proposal_inverses.list_for_proposal(
            tenant_id="tenant-a", project_id="proj-1", proposal_id="proposal-a"
        ) == [inverse]

    with (
        pytest.raises(sqlite3.IntegrityError, match="scope"),
        SqliteMemoryUnitOfWork(connection).transaction(CAPABILITY) as repos,
    ):
        repos.proposal_inverses.add(
            inverse.model_copy(update={"id": "inverse-cross", "tenant_id": "tenant-b"})
        )


def test_delete_by_origin_and_scrub_clean_inverse_ledger(
    connection: sqlite3.Connection, gateway: IngestionGateway
) -> None:
    curator = CuratorService(SqliteMemoryUnitOfWork(connection))
    content = "Unique fact from session one"
    excerpt = "unique excerpt from session one"
    created = gateway.ingest(
        _observation(content),
        channel=IngestionChannel.AGENT_ADAPTER,
    )
    connection.execute(
        "UPDATE memory_evidence SET excerpt = ? WHERE memory_id = ?",
        (excerpt, created.memory_id),
    )
    curator.promote(created.memory_id, actor="reviewer")
    version_row = connection.execute(
        "SELECT current_version_id FROM memory_items WHERE id = ?", (created.memory_id,)
    ).fetchone()
    assert version_row is not None
    version_id = str(version_row[0])
    referenced = curator.create_proposal(
        tenant_id="default",
        project_id="proj-1",
        origin=ProposalOrigin.AGENT,
        summary=f"review {content}",
        actor="agent-1",
        operations=(
            ReinforceOperation(
                op="reinforce",
                memory_id=created.memory_id,
                version_id=version_id,
                reason="reinforce",
                evidence_ref="ref-2",
            ),
        ),
    )
    quoted = curator.create_proposal(
        tenant_id="default",
        project_id="proj-1",
        origin=ProposalOrigin.AGENT,
        summary=f"draft mentions {content}",
        actor="agent-1",
        operations=(CreateOperation(op="create", content=f"other draft mentions {excerpt}"),),
    )
    with SqliteMemoryUnitOfWork(connection).transaction(CAPABILITY) as repos:
        repos.proposal_inverses.add(
            ProposalInverse(
                id="inverse-referenced",
                tenant_id="default",
                project_id="proj-1",
                proposal_id=referenced.id,
                operation_index=0,
                operation_name="reinforce",
                memory_id=created.memory_id,
                before_snapshot={"state": "ACTIVE"},
                created_at=NOW,
            )
        )
        repos.proposal_inverses.add(
            ProposalInverse(
                id="inverse-quoted",
                tenant_id="default",
                project_id="proj-1",
                proposal_id=quoted.id,
                operation_index=0,
                operation_name="create",
                memory_id=None,
                before_snapshot={"note": content, "excerpt": excerpt},
                created_at=NOW,
            )
        )

    result = curator.delete_by_origin(
        "session-1",
        actor="reviewer",
        reason="cleanup",
        idempotency_key="origin-key",
        tenant_id="default",
        project_id="proj-1",
    )

    assert created.memory_id in result.deleted_memory_ids
    assert connection.execute("SELECT COUNT(*) FROM memory_proposal_inverses").fetchone()[0] == 0
    assert content not in json.dumps(
        [tuple(row) for row in connection.execute("SELECT * FROM memory_proposal_inverses")]
    )
    assert excerpt not in json.dumps(
        [tuple(row) for row in connection.execute("SELECT * FROM memory_proposal_inverses")]
    )
    assert (
        connection.execute(
            "SELECT status FROM memory_proposals WHERE id = ?", (referenced.id,)
        ).fetchone()[0]
        == "REJECTED"
    )
