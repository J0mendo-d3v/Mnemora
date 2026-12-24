"""HTTP contract tests for the Tier 2 digest and veto-window undo (T20d1, S16)."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

from fastapi.testclient import TestClient

from mnemora.api import create_app
from mnemora.config.settings import Settings
from mnemora.config.tiering import (
    DEFAULT_TIER2_DIGEST_LIMIT,
    MAX_TIER2_DIGEST_LIMIT,
    Tier2AutoApplyConfig,
)
from mnemora.curator.service import CuratorService
from mnemora.infra.sqlite.connection import connect
from mnemora.infra.sqlite.memory_uow import SqliteMemoryUnitOfWork
from mnemora.ingestion.gateway import IngestionGateway
from mnemora.ingestion.observation import Observation
from mnemora.memory.enums import (
    Confidence,
    IngestionChannel,
    MemoryKind,
    MemoryType,
)
from mnemora.proposals.enums import (
    ProposalAutomationStatus,
    ProposalOrigin,
    ProposalStatus,
)
from mnemora.proposals.models import MemoryProposal, ReinforceOperation

API_TOKEN = "fixture-api-token-1234"
HUMAN_TOKEN = "fixture-human-token-1234"
TENANT = "default"
PROJECT = "proj-1"
NOW = datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)
TABLES = (
    "memory_items",
    "memory_evidence",
    "memory_events",
    "memory_proposals",
    "memory_proposal_decisions",
    "memory_proposal_inverses",
    "audit_events",
)


@dataclass(frozen=True)
class SeededProposal:
    memory_id: str
    proposal: MemoryProposal
    evidence_before: list[str]


def _settings(
    tmp_path: Path,
    *,
    tenant_id: str = TENANT,
    api_token: str | None = API_TOKEN,
    human_token: str | None = HUMAN_TOKEN,
) -> Settings:
    return Settings(
        database_path=tmp_path / f"tier2-api-{tenant_id}-{human_token is not None}.db",
        sqlite_busy_timeout_ms=1000,
        allowed_hosts=["127.0.0.1", "localhost", "[::1]", "testserver"],
        tenant_id=tenant_id,
        api_token=api_token,
        human_token=human_token,
    )


def _headers(*, human: bool = False, api: bool = True) -> dict[str, str]:
    headers: dict[str, str] = {}
    if api:
        headers["Authorization"] = f"Bearer {API_TOKEN}"
    if human:
        headers["X-Mnemora-Human"] = HUMAN_TOKEN
    return headers


def _observation(
    content: str,
    *,
    key: str,
    session_id: str,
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


def _evidence_ids(connection: sqlite3.Connection, memory_id: str) -> list[str]:
    return [
        str(row[0])
        for row in connection.execute(
            "SELECT id FROM memory_evidence WHERE memory_id = ? ORDER BY id", (memory_id,)
        ).fetchall()
    ]


def _seed_proposal(
    settings: Settings,
    *,
    content: str = "trusted fact",
    tenant_id: str = TENANT,
    project_id: str = PROJECT,
    channels: tuple[IngestionChannel, ...] = (IngestionChannel.CLI,),
    enabled: bool = True,
    clock: Callable[[], datetime] | None = None,
    evidence_ref: str = "artifact-extra",
) -> SeededProposal:
    connection = connect(settings.database_path, busy_timeout_ms=1000)
    try:
        config = (
            Tier2AutoApplyConfig.from_pairs([(tenant_id, project_id)])
            if enabled
            else Tier2AutoApplyConfig()
        )
        curator = CuratorService(
            SqliteMemoryUnitOfWork(connection),
            tier2_config=config,
            clock=clock,
        )
        gateway = IngestionGateway(curator)
        memory_id: str | None = None
        for index, channel in enumerate(channels):
            result = gateway.ingest(
                _observation(
                    content,
                    key=f"seed-key-{uuid4()}",
                    session_id=f"session-{index}",
                    tenant_id=tenant_id,
                    project_id=project_id,
                ),
                channel=channel,
            )
            memory_id = result.memory_id
        assert memory_id is not None
        curator.promote(memory_id, actor="reviewer")
        evidence_before = _evidence_ids(connection, memory_id)
        row = connection.execute(
            "SELECT current_version_id FROM memory_items WHERE id = ?", (memory_id,)
        ).fetchone()
        assert row is not None and row[0] is not None
        version_id = str(row[0])
        proposal = curator.create_proposal(
            tenant_id=tenant_id,
            project_id=project_id,
            origin=ProposalOrigin.AGENT,
            summary=f"reinforce {content}",
            actor="agent-1",
            operations=(
                ReinforceOperation(
                    op="reinforce",
                    memory_id=memory_id,
                    version_id=version_id,
                    reason="additional corroboration",
                    evidence_ref=evidence_ref,
                ),
            ),
        )
        return SeededProposal(
            memory_id=memory_id,
            proposal=proposal,
            evidence_before=evidence_before,
        )
    finally:
        connection.close()


def _table_counts(settings: Settings) -> dict[str, int]:
    connection = connect(settings.database_path, busy_timeout_ms=1000)
    try:
        return {
            table: int(connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])
            for table in TABLES
        }
    finally:
        connection.close()


def _proposal_status(settings: Settings, proposal_id: str) -> str:
    connection = connect(settings.database_path, busy_timeout_ms=1000)
    try:
        row = connection.execute(
            "SELECT status FROM memory_proposals WHERE id = ?", (proposal_id,)
        ).fetchone()
        assert row is not None
        return str(row[0])
    finally:
        connection.close()


def _undo(
    client: TestClient,
    proposal_id: str,
    *,
    headers: dict[str, str],
    body: dict[str, object] | None = None,
    project_id: str = PROJECT,
):
    payload_body: dict[str, object] = {
        "actor": "human-reviewer",
        "reason": "undo trusted change",
        "idempotency_key": "undo-key-1",
    }
    if body is not None:
        payload_body = body
    return client.post(
        f"/v1/memory/proposals/{proposal_id}/undo",
        params={"project_id": project_id},
        json=payload_body,
        headers=headers,
    )


def test_digest_route_is_read_only_and_returns_evidence_trust(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    app = create_app(settings)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        seeded = _seed_proposal(
            settings,
            channels=(IngestionChannel.CLI, IngestionChannel.AGENT_ADAPTER),
        )
        assert seeded.proposal.status is ProposalAutomationStatus.AUTO_APPLIED
        counts_before = _table_counts(settings)

        response = client.get(
            "/v1/memory/proposals/digest",
            params={"project_id": PROJECT},
            headers=_headers(),
        )

        assert response.status_code == 200, response.text
        body = response.json()
        assert body["tenant_id"] == TENANT
        assert body["project_id"] == PROJECT
        assert body["limit"] == DEFAULT_TIER2_DIGEST_LIMIT
        assert len(body["entries"]) == 1
        entry = body["entries"][0]
        assert entry["proposal_id"] == seeded.proposal.id
        assert entry["summary"] == "reinforce trusted fact"
        assert [operation["op"] for operation in entry["operations"]] == ["reinforce"]
        assert set(entry["evidence_trust"]) == {"USER", "AGENT"}
        assert entry["undo_available"] is True
        assert entry["window_end"] > entry["applied_at"]
        assert _table_counts(settings) == counts_before


def test_digest_route_bounds_page_size_and_rejects_invalid_scope(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    app = create_app(settings)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        _seed_proposal(settings, content="first trusted fact")
        _seed_proposal(
            settings,
            content="second trusted fact",
            evidence_ref="artifact-extra-2",
        )
        counts_before = _table_counts(settings)

        default_page = client.get(
            "/v1/memory/proposals/digest",
            params={"project_id": PROJECT},
            headers=_headers(),
        )
        assert default_page.status_code == 200, default_page.text
        assert default_page.json()["limit"] == DEFAULT_TIER2_DIGEST_LIMIT
        assert len(default_page.json()["entries"]) == 2

        max_page = client.get(
            "/v1/memory/proposals/digest",
            params={"project_id": PROJECT, "limit": MAX_TIER2_DIGEST_LIMIT},
            headers=_headers(),
        )
        assert max_page.status_code == 200, max_page.text
        assert max_page.json()["limit"] == MAX_TIER2_DIGEST_LIMIT

        limited = client.get(
            "/v1/memory/proposals/digest",
            params={"project_id": PROJECT, "limit": 1},
            headers=_headers(),
        )
        assert limited.status_code == 200, limited.text
        assert len(limited.json()["entries"]) == 1

        for params in (
            {"project_id": PROJECT, "limit": 0},
            {"project_id": PROJECT, "limit": -1},
            {"project_id": PROJECT, "limit": MAX_TIER2_DIGEST_LIMIT + 1},
            {"project_id": PROJECT, "limit": "not-a-number"},
            {},
        ):
            invalid = client.get(
                "/v1/memory/proposals/digest",
                params=params,
                headers=_headers(),
            )
            assert invalid.status_code == 422, (params, invalid.text)

        foreign_tenant = client.get(
            "/v1/memory/proposals/digest",
            params={"project_id": PROJECT, "tenant_id": "tenant-b"},
            headers=_headers(),
        )
        assert foreign_tenant.status_code == 403, foreign_tenant.text
        assert foreign_tenant.json() == {"detail": "tenant not allowed"}
        assert _table_counts(settings) == counts_before


def test_digest_and_undo_are_scoped_by_tenant_and_project(tmp_path: Path) -> None:
    settings = _settings(tmp_path, tenant_id="tenant-a")
    app = create_app(settings)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        own = _seed_proposal(settings, tenant_id="tenant-a", project_id="proj-1")
        other_project = _seed_proposal(
            settings,
            content="other project fact",
            tenant_id="tenant-a",
            project_id="proj-2",
        )
        other_tenant = _seed_proposal(
            settings,
            content="other tenant fact",
            tenant_id="tenant-b",
            project_id="proj-1",
        )
        assert own.proposal.status is ProposalAutomationStatus.AUTO_APPLIED
        assert other_project.proposal.status is ProposalAutomationStatus.AUTO_APPLIED
        assert other_tenant.proposal.status is ProposalAutomationStatus.AUTO_APPLIED

        own_digest = client.get(
            "/v1/memory/proposals/digest",
            params={"project_id": "proj-1"},
            headers=_headers(),
        )
        assert own_digest.status_code == 200, own_digest.text
        assert [entry["proposal_id"] for entry in own_digest.json()["entries"]] == [own.proposal.id]

        project_digest = client.get(
            "/v1/memory/proposals/digest",
            params={"project_id": "proj-2"},
            headers=_headers(),
        )
        assert project_digest.status_code == 200, project_digest.text
        assert [entry["proposal_id"] for entry in project_digest.json()["entries"]] == [
            other_project.proposal.id
        ]

        cross_tenant = _undo(
            client,
            other_tenant.proposal.id,
            headers=_headers(human=True),
        )
        assert cross_tenant.status_code == 404, cross_tenant.text
        assert _proposal_status(settings, other_tenant.proposal.id) == "AUTO_APPLIED"

        cross_project = _undo(
            client,
            own.proposal.id,
            headers=_headers(human=True),
            project_id="proj-2",
        )
        assert cross_project.status_code == 404, cross_project.text
        assert _proposal_status(settings, own.proposal.id) == "AUTO_APPLIED"


def test_undo_route_requires_human_credential_and_reverts(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    app = create_app(settings)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        seeded = _seed_proposal(settings)
        assert seeded.proposal.status is ProposalAutomationStatus.AUTO_APPLIED
        connection = connect(settings.database_path, busy_timeout_ms=1000)
        try:
            applied_evidence = _evidence_ids(connection, seeded.memory_id)
        finally:
            connection.close()
        assert len(applied_evidence) == len(seeded.evidence_before) + 1

        for denied_headers in (
            _headers(),
            {
                "Authorization": f"Bearer {API_TOKEN}",
                "X-Mnemora-Human": "wrong-human-token-1234",
            },
        ):
            denied = _undo(client, seeded.proposal.id, headers=denied_headers)
            assert denied.status_code == 403, denied.text
            assert denied.json() == {"detail": "human action requires the human credential"}
            assert _proposal_status(settings, seeded.proposal.id) == "AUTO_APPLIED"
            connection = connect(settings.database_path, busy_timeout_ms=1000)
            try:
                assert _evidence_ids(connection, seeded.memory_id) == applied_evidence
                reverted = int(
                    connection.execute(
                        "SELECT COUNT(*) FROM audit_events WHERE action = ?",
                        ("memory.proposal_reverted",),
                    ).fetchone()[0]
                )
            finally:
                connection.close()
            assert reverted == 0

        undone = _undo(client, seeded.proposal.id, headers=_headers(human=True))
        assert undone.status_code == 200, undone.text
        result = undone.json()
        assert result["proposal"]["status"] == "REVERTED"
        assert result["proposal"]["tier"] == 2
        assert result["changed_memory_ids"] == [seeded.memory_id]

        connection = connect(settings.database_path, busy_timeout_ms=1000)
        try:
            assert _evidence_ids(connection, seeded.memory_id) == seeded.evidence_before
            decision = connection.execute(
                "SELECT action, idempotency_key, actor, reason FROM memory_proposal_decisions "
                "WHERE proposal_id = ? AND idempotency_key = ?",
                (seeded.proposal.id, "undo-key-1"),
            ).fetchone()
            assert decision is not None
            assert tuple(decision) == (
                "reject",
                "undo-key-1",
                "human-reviewer",
                "undo trusted change",
            )
            reverted_audit = connection.execute(
                "SELECT actor FROM audit_events WHERE action = ? AND subject_id = ?",
                ("memory.proposal_reverted", seeded.proposal.id),
            ).fetchone()
            assert reverted_audit is not None and str(reverted_audit[0]) == "human-reviewer"
        finally:
            connection.close()
        assert _proposal_status(settings, seeded.proposal.id) == "REVERTED"

        counts_after_undo = _table_counts(settings)
        replay = _undo(client, seeded.proposal.id, headers=_headers(human=True))
        assert replay.status_code == 200, replay.text
        assert replay.json()["proposal"]["status"] == "REVERTED"
        assert _table_counts(settings) == counts_after_undo

        different_key = _undo(
            client,
            seeded.proposal.id,
            headers=_headers(human=True),
            body={
                "actor": "human-reviewer",
                "reason": "second undo",
                "idempotency_key": "undo-key-2",
            },
        )
        assert different_key.status_code == 409, different_key.text
        assert _table_counts(settings) == counts_after_undo

        digest = client.get(
            "/v1/memory/proposals/digest",
            params={"project_id": PROJECT},
            headers=_headers(),
        )
        assert digest.status_code == 200, digest.text
        assert digest.json()["entries"] == []


def test_undo_without_configured_human_token_accepts_api_token(tmp_path: Path) -> None:
    settings = _settings(tmp_path, human_token=None)
    app = create_app(settings)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        seeded = _seed_proposal(settings)
        response = _undo(
            client,
            seeded.proposal.id,
            headers=_headers(),
        )
        assert response.status_code == 200, response.text
        assert response.json()["proposal"]["status"] == "REVERTED"


def test_undo_route_maps_domain_errors_and_validates_body(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    app = create_app(settings)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        missing = _undo(client, "missing-proposal", headers=_headers(human=True))
        assert missing.status_code == 404, missing.text
        assert missing.json() == {"detail": "proposal not found"}

        pending = _seed_proposal(settings, content="pending fact", enabled=False)
        assert pending.proposal.status is ProposalStatus.PENDING
        wrong_status = _undo(client, pending.proposal.id, headers=_headers(human=True))
        assert wrong_status.status_code == 409, wrong_status.text
        assert _proposal_status(settings, pending.proposal.id) == "PENDING"

        expired_seed = _seed_proposal(
            settings,
            content="expired fact",
            clock=lambda: NOW - timedelta(days=2),
        )
        expired = _undo(client, expired_seed.proposal.id, headers=_headers(human=True))
        assert expired.status_code == 409, expired.text
        assert "veto window" in expired.json()["detail"]
        assert _proposal_status(settings, expired_seed.proposal.id) == "AUTO_APPLIED"

        stale_seed = _seed_proposal(settings, content="stale fact")
        connection = connect(settings.database_path, busy_timeout_ms=1000)
        try:
            CuratorService(SqliteMemoryUnitOfWork(connection)).deprecate(
                stale_seed.memory_id,
                actor="reviewer",
                reason="changed after auto-apply",
            )
        finally:
            connection.close()
        stale = _undo(client, stale_seed.proposal.id, headers=_headers(human=True))
        assert stale.status_code == 409, stale.text
        assert _proposal_status(settings, stale_seed.proposal.id) == "AUTO_APPLIED"

        target = _seed_proposal(settings, content="body validation fact")
        invalid_bodies: list[tuple[dict[str, object], dict[str, str]]] = [
            (
                {"actor": "human-reviewer", "idempotency_key": "undo-key-1"},
                _headers(human=True),
            ),
            (
                {
                    "actor": "human-reviewer",
                    "reason": "ok",
                    "idempotency_key": "undo-key-1",
                    "extra": "no",
                },
                _headers(human=True),
            ),
            (
                {
                    "actor": "human-reviewer",
                    "reason": "ok",
                    "idempotency_key": "sk-abcdefghijklmnopqrstuvwx",
                },
                _headers(human=True),
            ),
            (
                {
                    "actor": "human-reviewer",
                    "reason": "token=supersecretvalue",
                    "idempotency_key": "undo-key-1",
                },
                _headers(human=True),
            ),
        ]
        for bad_body, bad_headers in invalid_bodies:
            invalid = _undo(
                client,
                target.proposal.id,
                headers=bad_headers,
                body=bad_body,
            )
            assert invalid.status_code == 422, (bad_body, invalid.text)
            assert _proposal_status(settings, target.proposal.id) == "AUTO_APPLIED"

        foreign_tenant = client.post(
            f"/v1/memory/proposals/{target.proposal.id}/undo",
            params={"project_id": PROJECT, "tenant_id": "tenant-b"},
            json={
                "actor": "human-reviewer",
                "reason": "undo trusted change",
                "idempotency_key": "undo-key-1",
            },
            headers=_headers(human=True),
        )
        assert foreign_tenant.status_code == 403, foreign_tenant.text


def test_proposal_response_exposes_server_tier_read_only(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    app = create_app(settings)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        ingested = client.post(
            "/v1/memory/ingest",
            headers=_headers(),
            json={
                "project_id": PROJECT,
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
        promoted = client.post(
            f"/v1/memory/{memory_id}/promote",
            params={"project_id": PROJECT},
            headers=_headers(human=True),
            json={
                "actor": "human-reviewer",
                "reason": "reviewed",
                "idempotency_key": "promote-http-fact",
            },
        )
        assert promoted.status_code == 200, promoted.text
        detail = client.get(
            f"/v1/memory/{memory_id}",
            params={"project_id": PROJECT},
            headers=_headers(),
        )
        assert detail.status_code == 200, detail.text
        version_id = str(detail.json()["version_id"])

        body: dict[str, object] = {
            "project_id": PROJECT,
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
        }
        created = client.post(
            "/v1/memory/proposals",
            headers=_headers(),
            json=body,
        )
        assert created.status_code == 201, created.text
        proposal = created.json()
        assert proposal["status"] == "PENDING"
        assert proposal["tier"] == 2

        listed = client.get(
            "/v1/memory/proposals",
            params={"project_id": PROJECT},
            headers=_headers(),
        )
        assert listed.status_code == 200, listed.text
        assert listed.json()["proposals"][0]["tier"] == 2

        declared = client.post(
            "/v1/memory/proposals",
            headers=_headers(),
            json={**body, "tier": 2},
        )
        assert declared.status_code == 422, declared.text
