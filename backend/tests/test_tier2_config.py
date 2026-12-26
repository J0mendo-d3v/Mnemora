"""Tests for persisted Tier 2 project configuration (T20d1b, S16)."""

from __future__ import annotations

import hashlib
import json
import shutil
import sqlite3
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from mnemora.api import create_app
from mnemora.config.settings import Settings
from mnemora.config.tiering import (
    DEFAULT_VETO_WINDOW,
    MAX_VETO_WINDOW,
    MIN_VETO_WINDOW,
    Tier2AutoApplyConfig,
)
from mnemora.curator.service import CuratorService
from mnemora.infra.sqlite.connection import connect
from mnemora.infra.sqlite.memory_repository import SqliteMemoryEvidenceRepository
from mnemora.infra.sqlite.memory_uow import SqliteMemoryUnitOfWork
from mnemora.infra.sqlite.migrations import MIGRATIONS_DIR, apply_migrations
from mnemora.ingestion.gateway import IngestionGateway
from mnemora.ingestion.observation import Observation
from mnemora.memory.enums import Confidence, IngestionChannel, MemoryKind, MemoryType
from mnemora.memory.errors import (
    InvalidMemoryTransitionError,
    MemoryConstraintError,
    MemoryIdempotencyConflictError,
    MemoryNotFoundError,
    MemoryValidationError,
)
from mnemora.proposals.enums import ProposalAutomationStatus, ProposalOrigin, ProposalStatus
from mnemora.proposals.errors import ProposalConflictError
from mnemora.proposals.models import ReinforceOperation

API_TOKEN = "fixture-api-token-1234"
HUMAN_TOKEN = "fixture-human-token-1234"
TENANT = "default"
PROJECT = "proj-1"
NOW = datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)
ALL_MIGRATIONS = tuple(sorted(path.name for path in MIGRATIONS_DIR.glob("*.sql")))


class MutableClock:
    def __init__(self, current: datetime = NOW) -> None:
        self.current = current

    def __call__(self) -> datetime:
        return self.current

    def advance(self, delta: timedelta) -> None:
        self.current = self.current + delta


@pytest.fixture
def db(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    connection = connect(tmp_path / "tier2-config.db", busy_timeout_ms=1000)
    apply_migrations(connection)
    try:
        yield connection
    finally:
        connection.close()


def _settings(tmp_path: Path) -> Settings:
    return Settings(
        database_path=tmp_path / "tier2-config-api.db",
        sqlite_busy_timeout_ms=1000,
        allowed_hosts=["127.0.0.1", "localhost", "[::1]", "testserver"],
        tenant_id=TENANT,
        api_token=API_TOKEN,
        human_token=HUMAN_TOKEN,
    )


def _headers(*, human: bool = False) -> dict[str, str]:
    headers = {"Authorization": f"Bearer {API_TOKEN}"}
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


def _ingest(
    curator: CuratorService,
    content: str,
    *,
    key: str,
    session_id: str = "session-1",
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
        channel=IngestionChannel.AGENT_ADAPTER,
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
                reason="additional corroboration",
                evidence_ref=evidence_ref,
            ),
        ),
    )


def _audits(connection: sqlite3.Connection) -> list[dict[str, Any]]:
    rows = connection.execute(
        "SELECT tenant_id, actor, action, subject_type, subject_id, payload FROM audit_events "
        "ORDER BY created_at, id"
    ).fetchall()
    return [
        {
            "tenant_id": str(row["tenant_id"]),
            "actor": str(row["actor"]),
            "action": str(row["action"]),
            "subject_type": str(row["subject_type"]),
            "subject_id": str(row["subject_id"]),
            "payload": json.loads(str(row["payload"])),
        }
        for row in rows
    ]


def _count(connection: sqlite3.Connection, table: str) -> int:
    row = connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()
    assert row is not None
    return int(row[0])


def _base_migrations_dir(tmp_path: Path, max_version: str = "0019") -> Path:
    base_dir = tmp_path / f"base-migrations-{max_version}"
    base_dir.mkdir(parents=True)
    for name in ALL_MIGRATIONS:
        if name[:4] <= max_version:
            shutil.copyfile(MIGRATIONS_DIR / name, base_dir / name)
    return base_dir


def test_tier2_config_migration_upgrades_v19_preserving_data_and_defaults(
    tmp_path: Path,
) -> None:
    base_dir = _base_migrations_dir(tmp_path)
    connection = connect(tmp_path / "upgrade.db", busy_timeout_ms=1000)
    try:
        base_state = apply_migrations(connection, migrations_dir=base_dir)
        assert base_state.applied_count == 19
        assert base_state.latest_version == 19
        connection.execute(
            """
            INSERT INTO memory_items (
                id, tenant_id, project_id, memory_type, state, confidence, content_hash,
                current_version_id, created_at, updated_at, kind
            ) VALUES (
                'memory-1', 'default', 'proj-1', 'PROJECT_MEMORY', 'ACTIVE', 'HIGH',
                'hash-1', NULL, ?, ?, 'fact'
            )
            """,
            (NOW.isoformat(), NOW.isoformat()),
        )

        state = apply_migrations(connection)

        assert state.applied_count == 24
        assert state.latest_version == 24
        assert state.latest_name == "code_extractor_version"
        assert [tuple(row) for row in connection.execute("PRAGMA integrity_check")] == [("ok",)]
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
        checksum_row = connection.execute(
            "SELECT checksum FROM schema_migrations WHERE version = 20"
        ).fetchone()
        assert checksum_row is not None
        assert (
            str(checksum_row[0])
            == hashlib.sha256(
                (MIGRATIONS_DIR / "0020_tier2_project_config.sql").read_bytes()
            ).hexdigest()
        )
        assert (
            str(
                connection.execute(
                    "SELECT content_hash FROM memory_items WHERE id = 'memory-1'"
                ).fetchone()[0]
            )
            == "hash-1"
        )

        # Missing configuration means disabled with the documented default window.
        curator = CuratorService(SqliteMemoryUnitOfWork(connection), clock=MutableClock(NOW))
        default_config = curator.get_tier2_config(tenant_id=TENANT, project_id=PROJECT)
        assert default_config.enabled is False
        assert default_config.veto_window == DEFAULT_VETO_WINDOW
        assert default_config.updated_at is None
        assert default_config.updated_by is None

        connection.execute(
            """
            INSERT INTO memory_tier2_project_config (
                tenant_id, project_id, updated_at, updated_by
            ) VALUES ('default', 'proj-1', ?, 'human-reviewer')
            """,
            (NOW.isoformat(),),
        )
        row = connection.execute(
            "SELECT enabled, veto_window_seconds FROM memory_tier2_project_config "
            "WHERE tenant_id = 'default' AND project_id = 'proj-1'"
        ).fetchone()
        assert tuple(row) == (0, int(DEFAULT_VETO_WINDOW.total_seconds()))
    finally:
        connection.close()


def test_tier2_config_migration_rejects_out_of_bounds_windows_and_enabled_values(
    tmp_path: Path,
) -> None:
    connection = connect(tmp_path / "constraints.db", busy_timeout_ms=1000)
    try:
        apply_migrations(connection)
        insert_sql = """
            INSERT INTO memory_tier2_project_config (
                tenant_id, project_id, enabled, veto_window_seconds, updated_at, updated_by
            ) VALUES (?, ?, ?, ?, ?, 'human-reviewer')
        """
        for index, bad_window in enumerate(
            (
                int(MIN_VETO_WINDOW.total_seconds()) - 1,
                int(MAX_VETO_WINDOW.total_seconds()) + 1,
            )
        ):
            with pytest.raises(sqlite3.IntegrityError):
                connection.execute(
                    insert_sql,
                    ("default", f"bad-window-{index}", 0, bad_window, NOW.isoformat()),
                )
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                insert_sql,
                ("default", "bad-enabled", 2, 3600, NOW.isoformat()),
            )
        connection.execute(
            insert_sql,
            (
                "default",
                "valid-project",
                1,
                int(MIN_VETO_WINDOW.total_seconds()),
                NOW.isoformat(),
            ),
        )
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                "UPDATE memory_tier2_project_config SET veto_window_seconds = ? "
                "WHERE project_id = 'valid-project'",
                (int(MAX_VETO_WINDOW.total_seconds()) + 1,),
            )
    finally:
        connection.close()


def test_persisted_config_controls_auto_apply_and_isolates_tenant_and_project(
    db: sqlite3.Connection,
) -> None:
    clock = MutableClock(NOW)
    curator = CuratorService(SqliteMemoryUnitOfWork(db), clock=clock)
    memory_a = _ingest(curator, "tenant a fact", key="a1", tenant_id="tenant-a")
    memory_other_project = _ingest(
        curator,
        "tenant a other project fact",
        key="a2",
        tenant_id="tenant-a",
        project_id="proj-2",
    )
    memory_other_tenant = _ingest(
        curator,
        "tenant b fact",
        key="b1",
        tenant_id="tenant-b",
    )
    curator.promote(memory_a, actor="reviewer")
    curator.promote(memory_other_project, actor="reviewer")
    curator.promote(memory_other_tenant, actor="reviewer")

    pending = _reinforce_proposal(
        curator, db, memory_a, tenant_id="tenant-a", evidence_ref="extra-0"
    )
    assert pending.status is ProposalStatus.PENDING

    configured = curator.set_tier2_config(
        tenant_id="tenant-a",
        project_id=PROJECT,
        enabled=True,
        veto_window=timedelta(hours=2),
        actor="human-reviewer",
    )
    assert configured.enabled is True
    assert configured.veto_window == timedelta(hours=2)

    applied = _reinforce_proposal(
        curator, db, memory_a, tenant_id="tenant-a", evidence_ref="extra-1"
    )
    other_project = _reinforce_proposal(
        curator,
        db,
        memory_other_project,
        tenant_id="tenant-a",
        project_id="proj-2",
        evidence_ref="extra-2",
    )
    other_tenant = _reinforce_proposal(
        curator,
        db,
        memory_other_tenant,
        tenant_id="tenant-b",
        project_id=PROJECT,
        evidence_ref="extra-3",
    )
    assert applied.status is ProposalAutomationStatus.AUTO_APPLIED
    assert other_project.status is ProposalStatus.PENDING
    assert other_tenant.status is ProposalStatus.PENDING

    disabled = curator.set_tier2_config(
        tenant_id="tenant-a",
        project_id=PROJECT,
        enabled=False,
        veto_window=timedelta(hours=2),
        actor="human-reviewer",
    )
    assert disabled.enabled is False
    after_disable = _reinforce_proposal(
        curator, db, memory_a, tenant_id="tenant-a", evidence_ref="extra-4"
    )
    assert after_disable.status is ProposalStatus.PENDING
    assert curator.get_tier2_config(tenant_id="tenant-a", project_id=PROJECT).enabled is False
    assert curator.get_tier2_config(tenant_id="tenant-b", project_id=PROJECT).enabled is False
    assert curator.get_tier2_config(tenant_id="tenant-a", project_id="proj-2").enabled is False


def test_persisted_veto_window_governs_digest_and_undo(db: sqlite3.Connection) -> None:
    clock = MutableClock(NOW)
    curator = CuratorService(SqliteMemoryUnitOfWork(db), clock=clock)
    curator.set_tier2_config(
        tenant_id=TENANT,
        project_id=PROJECT,
        enabled=True,
        veto_window=timedelta(hours=2),
        actor="human-reviewer",
    )
    memory_id = _ingest(curator, "trusted fact", key="window-1")
    curator.promote(memory_id, actor="reviewer")
    proposal = _reinforce_proposal(curator, db, memory_id, evidence_ref="window-extra")
    assert proposal.status is ProposalAutomationStatus.AUTO_APPLIED

    digest = curator.list_tier2_digest(tenant_id=TENANT, project_id=PROJECT)
    assert len(digest.entries) == 1
    assert digest.entries[0].window_end == NOW + timedelta(hours=2)
    assert digest.entries[0].undo_available is True

    clock.advance(timedelta(hours=2))
    with pytest.raises(ProposalConflictError, match="veto window"):
        curator.undo_tier2_proposal(
            proposal.id,
            tenant_id=TENANT,
            project_id=PROJECT,
            actor="human-reviewer",
        )


def test_injected_tier2_config_still_overrides_persisted_settings(
    db: sqlite3.Connection,
) -> None:
    injected_enabled = CuratorService(
        SqliteMemoryUnitOfWork(db),
        tier2_config=Tier2AutoApplyConfig.from_pairs([(TENANT, PROJECT)]),
        clock=MutableClock(NOW),
    )
    enabled_memory = _ingest(injected_enabled, "injected enabled fact", key="override-1")
    injected_enabled.promote(enabled_memory, actor="reviewer")
    enabled_proposal = _reinforce_proposal(
        injected_enabled, db, enabled_memory, evidence_ref="override-extra-1"
    )
    assert enabled_proposal.status is ProposalAutomationStatus.AUTO_APPLIED

    CuratorService(SqliteMemoryUnitOfWork(db), clock=MutableClock(NOW)).set_tier2_config(
        tenant_id=TENANT,
        project_id=PROJECT,
        enabled=True,
        veto_window=DEFAULT_VETO_WINDOW,
        actor="human-reviewer",
    )
    injected_disabled = CuratorService(
        SqliteMemoryUnitOfWork(db),
        tier2_config=Tier2AutoApplyConfig(),
        clock=MutableClock(NOW),
    )
    disabled_memory = _ingest(injected_disabled, "injected disabled fact", key="override-2")
    injected_disabled.promote(disabled_memory, actor="reviewer")
    disabled_proposal = _reinforce_proposal(
        injected_disabled, db, disabled_memory, evidence_ref="override-extra-2"
    )
    assert disabled_proposal.status is ProposalStatus.PENDING


def test_set_tier2_config_audits_human_actor_and_is_idempotent(
    db: sqlite3.Connection,
) -> None:
    clock = MutableClock(NOW)
    curator = CuratorService(SqliteMemoryUnitOfWork(db), clock=clock)

    first = curator.set_tier2_config(
        tenant_id=TENANT,
        project_id=PROJECT,
        enabled=True,
        veto_window=timedelta(minutes=5),
        actor="alice",
    )
    assert first.enabled is True
    assert first.veto_window == timedelta(minutes=5)
    assert first.updated_at == NOW
    assert first.updated_by == "alice"
    audits = [row for row in _audits(db) if row["action"] == "memory.tier2_config_updated"]
    assert len(audits) == 1
    assert audits[0]["tenant_id"] == TENANT
    assert audits[0]["actor"] == "alice"
    assert audits[0]["subject_type"] == "memory_tier2_config"
    assert audits[0]["subject_id"] == f"{TENANT}:{PROJECT}"
    assert audits[0]["payload"]["enabled"] is True
    assert audits[0]["payload"]["veto_window_seconds"] == 300

    clock.advance(timedelta(minutes=1))
    replay = curator.set_tier2_config(
        tenant_id=TENANT,
        project_id=PROJECT,
        enabled=True,
        veto_window=timedelta(minutes=5),
        actor="bob",
    )
    assert replay == first
    assert len([row for row in _audits(db) if row["action"] == "memory.tier2_config_updated"]) == 1

    changed = curator.set_tier2_config(
        tenant_id=TENANT,
        project_id=PROJECT,
        enabled=False,
        veto_window=timedelta(minutes=5),
        actor="bob",
    )
    assert changed.enabled is False
    assert changed.updated_at == NOW + timedelta(minutes=1)
    assert changed.updated_by == "bob"
    audits = [row for row in _audits(db) if row["action"] == "memory.tier2_config_updated"]
    assert len(audits) == 2
    assert audits[1]["actor"] == "bob"
    assert audits[1]["payload"]["enabled"] is False
    assert audits[1]["payload"]["previous_enabled"] is True


def _ingest_http(client: TestClient, content: str, *, key: str, project: str = PROJECT) -> str:
    response = client.post(
        "/v1/memory/ingest",
        headers=_headers(),
        json={
            "project_id": project,
            "memory_type": "PROJECT_MEMORY",
            "content": content,
            "actor": "developer",
            "session_id": f"session-{key}",
            "harness": "pi",
            "timestamp": "2026-01-02T03:04:05+00:00",
            "event_type": "observation",
            "confidence": "HIGH",
            "source_type": "session",
            "artifact_ref": f"artifact-{key}",
            "evidence_refs": [f"artifact-{key}"],
            "evidence_type": "artifact",
            "idempotency_key": key,
        },
    )
    assert response.status_code == 201, response.text
    return str(response.json()["memory_id"])


def _promote_http(client: TestClient, memory_id: str, *, key: str, project: str = PROJECT) -> str:
    promoted = client.post(
        f"/v1/memory/{memory_id}/promote",
        params={"project_id": project},
        headers=_headers(human=True),
        json={
            "actor": "human-reviewer",
            "reason": "reviewed",
            "idempotency_key": key,
        },
    )
    assert promoted.status_code == 200, promoted.text
    detail = client.get(
        f"/v1/memory/{memory_id}",
        params={"project_id": project},
        headers=_headers(),
    )
    assert detail.status_code == 200, detail.text
    return str(detail.json()["version_id"])


def _create_reinforce_http(
    client: TestClient,
    memory_id: str,
    version_id: str,
    *,
    evidence_ref: str,
    project: str = PROJECT,
):
    return client.post(
        "/v1/memory/proposals",
        headers=_headers(),
        json={
            "project_id": project,
            "origin": "agent",
            "summary": "reinforce over http",
            "actor": "agent-1",
            "operations": [
                {
                    "op": "reinforce",
                    "memory_id": memory_id,
                    "version_id": version_id,
                    "reason": "http corroboration",
                    "evidence_ref": evidence_ref,
                }
            ],
        },
    )


def test_config_http_routes_defaults_credential_audit_idempotence_and_auto_apply(
    tmp_path: Path,
) -> None:
    settings = _settings(tmp_path)
    app = create_app(settings)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        default = client.get(
            "/v1/memory/proposals/config",
            params={"project_id": PROJECT},
            headers=_headers(),
        )
        assert default.status_code == 200, default.text
        assert default.json() == {
            "tenant_id": TENANT,
            "project_id": PROJECT,
            "enabled": False,
            "veto_window_seconds": int(DEFAULT_VETO_WINDOW.total_seconds()),
            "updated_at": None,
            "updated_by": None,
        }

        memory_id = _ingest_http(client, "trusted http fact", key="http-config-1")
        version_id = _promote_http(client, memory_id, key="promote-config-1")
        pending = _create_reinforce_http(client, memory_id, version_id, evidence_ref="http-extra-0")
        assert pending.status_code == 201, pending.text
        assert pending.json()["status"] == "PENDING"

        payload = {"enabled": True, "veto_window_seconds": 3600, "actor": "human-reviewer"}
        for denied_headers in (
            _headers(),
            {
                "Authorization": f"Bearer {API_TOKEN}",
                "X-Mnemora-Human": "wrong-human-token-1234",
            },
        ):
            denied = client.put(
                "/v1/memory/proposals/config",
                params={"project_id": PROJECT},
                json=payload,
                headers=denied_headers,
            )
            assert denied.status_code == 403, denied.text
            assert denied.json() == {"detail": "human action requires the human credential"}

        still_default = client.get(
            "/v1/memory/proposals/config",
            params={"project_id": PROJECT},
            headers=_headers(),
        )
        assert still_default.status_code == 200, still_default.text
        assert still_default.json()["enabled"] is False
        second_pending = _create_reinforce_http(
            client, memory_id, version_id, evidence_ref="http-extra-1"
        )
        assert second_pending.status_code == 201, second_pending.text
        assert second_pending.json()["status"] == "PENDING"

        for bad_payload in (
            {"enabled": True, "veto_window_seconds": 59, "actor": "human-reviewer"},
            {
                "enabled": True,
                "veto_window_seconds": int(MAX_VETO_WINDOW.total_seconds()) + 1,
                "actor": "human-reviewer",
            },
            {"enabled": True, "veto_window_seconds": 3600, "actor": "sk-abcdefghijklmnopqrstuvwx"},
            {"enabled": True, "veto_window_seconds": 3600, "actor": "human-reviewer", "x": 1},
        ):
            invalid = client.put(
                "/v1/memory/proposals/config",
                params={"project_id": PROJECT},
                json=bad_payload,
                headers=_headers(human=True),
            )
            assert invalid.status_code == 422, (bad_payload, invalid.text)
        assert [
            row["action"]
            for row in _audits_connection(settings)
            if row["action"] == "memory.tier2_config_updated"
        ] == []

        updated = client.put(
            "/v1/memory/proposals/config",
            params={"project_id": PROJECT},
            json=payload,
            headers=_headers(human=True),
        )
        assert updated.status_code == 200, updated.text
        body = updated.json()
        assert body["enabled"] is True
        assert body["veto_window_seconds"] == 3600
        assert body["updated_by"] == "human-reviewer"
        assert body["updated_at"] is not None
        audits = [
            row
            for row in _audits_connection(settings)
            if row["action"] == "memory.tier2_config_updated"
        ]
        assert len(audits) == 1
        assert audits[0]["actor"] == "human-reviewer"
        assert audits[0]["payload"]["enabled"] is True
        assert audits[0]["payload"]["veto_window_seconds"] == 3600

        applied = _create_reinforce_http(client, memory_id, version_id, evidence_ref="http-extra-2")
        assert applied.status_code == 201, applied.text
        assert applied.json()["status"] == "AUTO_APPLIED"

        replay = client.put(
            "/v1/memory/proposals/config",
            params={"project_id": PROJECT},
            json=payload,
            headers=_headers(human=True),
        )
        assert replay.status_code == 200, replay.text
        assert replay.json() == body
        audits = [
            row
            for row in _audits_connection(settings)
            if row["action"] == "memory.tier2_config_updated"
        ]
        assert len(audits) == 1

        foreign = client.put(
            "/v1/memory/proposals/config",
            params={"project_id": PROJECT, "tenant_id": "tenant-b"},
            json=payload,
            headers=_headers(human=True),
        )
        assert foreign.status_code == 403, foreign.text

        disabled = client.put(
            "/v1/memory/proposals/config",
            params={"project_id": PROJECT},
            json={"enabled": False, "veto_window_seconds": 3600, "actor": "human-reviewer"},
            headers=_headers(human=True),
        )
        assert disabled.status_code == 200, disabled.text
        assert disabled.json()["enabled"] is False
        after_disable = _create_reinforce_http(
            client, memory_id, version_id, evidence_ref="http-extra-3"
        )
        assert after_disable.status_code == 201, after_disable.text
        assert after_disable.json()["status"] == "PENDING"


def _audits_connection(settings: Settings) -> list[dict[str, Any]]:
    connection = connect(settings.database_path, busy_timeout_ms=1000)
    try:
        return _audits(connection)
    finally:
        connection.close()


def test_undo_route_maps_memory_layer_errors(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    app = create_app(settings)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        memory_id = _ingest_http(client, "undo mapping fact", key="undo-map-1")
        version_id = _promote_http(client, memory_id, key="undo-map-promote")
        configured = client.put(
            "/v1/memory/proposals/config",
            params={"project_id": PROJECT},
            json={"enabled": True, "veto_window_seconds": 3600, "actor": "human-reviewer"},
            headers=_headers(human=True),
        )
        assert configured.status_code == 200, configured.text
        created = _create_reinforce_http(
            client, memory_id, version_id, evidence_ref="undo-map-extra"
        )
        assert created.status_code == 201, created.text
        proposal_id = str(created.json()["id"])
        assert created.json()["status"] == "AUTO_APPLIED"

        cases = [
            (InvalidMemoryTransitionError("invalid transition"), 409),
            (MemoryConstraintError("constraint rejected revert"), 409),
            (MemoryIdempotencyConflictError("idempotency conflict"), 409),
            (MemoryNotFoundError("memory does not exist"), 404),
            (MemoryValidationError("invalid memory input"), 422),
        ]
        original = CuratorService.undo_tier2_proposal
        for error, expected_status in cases:

            def fail(
                self: CuratorService,
                *args: object,
                _error: Exception = error,
                **kwargs: object,
            ):
                del self, args, kwargs
                raise _error

            CuratorService.undo_tier2_proposal = fail  # type: ignore[method-assign]
            try:
                response = client.post(
                    f"/v1/memory/proposals/{proposal_id}/undo",
                    params={"project_id": PROJECT},
                    headers=_headers(human=True),
                    json={
                        "actor": "human-reviewer",
                        "reason": "undo auto-applied change",
                        "idempotency_key": f"undo-error-{expected_status}",
                    },
                )
            finally:
                CuratorService.undo_tier2_proposal = original  # type: ignore[method-assign]
            assert response.status_code == expected_status, (error, response.text)
            assert response.json() == {"detail": str(error)}


def test_undo_route_maps_constraint_error_from_revert_transaction(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = _settings(tmp_path)
    app = create_app(settings)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        memory_id = _ingest_http(client, "forced revert constraint fact", key="undo-real-1")
        version_id = _promote_http(client, memory_id, key="undo-real-promote")
        configured = client.put(
            "/v1/memory/proposals/config",
            params={"project_id": PROJECT},
            json={"enabled": True, "veto_window_seconds": 3600, "actor": "human-reviewer"},
            headers=_headers(human=True),
        )
        assert configured.status_code == 200, configured.text
        created = _create_reinforce_http(
            client, memory_id, version_id, evidence_ref="undo-real-extra"
        )
        assert created.status_code == 201, created.text
        proposal_id = str(created.json()["id"])
        assert created.json()["status"] == "AUTO_APPLIED"

        def fail_delete(self: SqliteMemoryEvidenceRepository, evidence_ids: object) -> int:
            del self, evidence_ids
            raise MemoryConstraintError("constraint rejected evidence delete")

        monkeypatch.setattr(SqliteMemoryEvidenceRepository, "delete_for_ids", fail_delete)
        response = client.post(
            f"/v1/memory/proposals/{proposal_id}/undo",
            params={"project_id": PROJECT},
            headers=_headers(human=True),
            json={
                "actor": "human-reviewer",
                "reason": "undo auto-applied change",
                "idempotency_key": "undo-real-1",
            },
        )
        assert response.status_code == 409, response.text
        assert response.json() == {"detail": "constraint rejected evidence delete"}
        connection = connect(settings.database_path, busy_timeout_ms=1000)
        try:
            status = connection.execute(
                "SELECT status FROM memory_proposals WHERE id = ?", (proposal_id,)
            ).fetchone()
        finally:
            connection.close()
        assert status is not None and str(status[0]) == "AUTO_APPLIED"
