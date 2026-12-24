"""Behavior tests for the session-start memory index (T14, S8)."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID

import pytest
from fastapi.testclient import TestClient

from memory_api_support import connection as app_connection
from memory_api_support import delete_with_consent, payload
from mnemora.api import create_app
from mnemora.config.settings import Settings
from mnemora.config.tiering import Tier2AutoApplyConfig
from mnemora.curator.service import CuratorService
from mnemora.infra.sqlite.connection import connect
from mnemora.infra.sqlite.memory_retrieval import SqliteMemoryRetrievalRepository
from mnemora.infra.sqlite.memory_uow import SqliteMemoryUnitOfWork
from mnemora.infra.sqlite.migrations import apply_migrations
from mnemora.ingestion.gateway import IngestionGateway
from mnemora.ingestion.observation import Observation
from mnemora.memory import entities as memory_entities
from mnemora.memory.enums import Confidence, IngestionChannel, MemoryKind, MemoryType
from mnemora.memory.ingest import IngestRequest
from mnemora.memory.normalization import content_hash
from mnemora.proposals.enums import ProposalOrigin
from mnemora.proposals.models import ReinforceOperation
from mnemora.retrieval.service import RetrievalService

NOW = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
SECRET = "sk-abcdefghijklmnopqrstuvwx"


class MutableClock:
    def __init__(self, current: datetime = NOW) -> None:
        self.current = current

    def now(self) -> datetime:
        return self.current


@pytest.fixture
def connection(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    conn = connect(tmp_path / "session-index.db", busy_timeout_ms=1000)
    apply_migrations(conn)
    try:
        yield conn
    finally:
        conn.close()


@pytest.fixture
def curator_service(connection: sqlite3.Connection) -> CuratorService:
    return CuratorService(SqliteMemoryUnitOfWork(connection))


def _request(content: str, *, key: str, **overrides: object) -> IngestRequest:
    fields: dict[str, object] = {
        "tenant_id": "default",
        "project_id": "proj-1",
        "memory_type": MemoryType.PROJECT_MEMORY,
        "content": content,
        "content_hash": content_hash(content),
        "actor": "developer",
        "session_id": "session-1",
        "harness": "pi",
        "event_type": "observation",
        "confidence": Confidence.HIGH,
        "source_type": "session",
        "artifact_ref": f"artifact-{key}",
        "evidence_type": "artifact",
        "evidence_refs": (f"artifact-{key}",),
        "observed_at": NOW,
        "idempotency_key": key,
    }
    fields.update(overrides)
    return IngestRequest(**fields)  # type: ignore[arg-type]


def _ingest(
    curator: CuratorService,
    content: str,
    *,
    key: str,
    active: bool = True,
    **overrides: object,
):
    result = curator.ingest(_request(content, key=key, **overrides))
    if active:
        curator.promote(
            result.memory_id,
            actor="reviewer",
            project_id=str(overrides.get("project_id", "proj-1")),
        )
    return result


def _service(
    connection: sqlite3.Connection,
    clock: MutableClock | None = None,
    *,
    session_index_enabled: bool = False,
) -> RetrievalService:
    repository = SqliteMemoryRetrievalRepository(connection, clock=clock or MutableClock())
    return RetrievalService(repository, session_index_enabled=session_index_enabled)


def _short_ref(memory_id: str, kind: MemoryKind) -> str:
    return f"{kind.value[0]}{memory_id[:6]}"


def test_session_index_renders_ordered_index_with_counts_and_footer(
    connection: sqlite3.Connection, curator_service: CuratorService
) -> None:
    constraint = _ingest(
        curator_service, "No usar MongoDB", key="constraint", kind=MemoryKind.CONSTRAINT
    )
    decision = _ingest(
        curator_service,
        "PostgreSQL por pgvector",
        key="decision",
        kind=MemoryKind.DECISION,
        valid_from=datetime(2026, 11, 1, tzinfo=UTC),
    )
    gotcha = _ingest(
        curator_service, "Cuidado con migraciones", key="gotcha", kind=MemoryKind.GOTCHA
    )
    fact = _ingest(curator_service, "La base usa WAL", key="fact")
    convention = _ingest(
        curator_service, "Formato ISO", key="convention", kind=MemoryKind.CONVENTION
    )
    _ingest(curator_service, "candidato uno", key="candidate-1", active=False)
    _ingest(curator_service, "candidato dos", key="candidate-2", active=False)

    index = _service(connection).session_index(tenant_id="default", project_id="proj-1")

    expected_refs = [
        _short_ref(constraint.memory_id, MemoryKind.CONSTRAINT),
        _short_ref(decision.memory_id, MemoryKind.DECISION),
        _short_ref(gotcha.memory_id, MemoryKind.GOTCHA),
        _short_ref(fact.memory_id, MemoryKind.FACT),
        _short_ref(convention.memory_id, MemoryKind.CONVENTION),
    ]
    assert index.text == "\n".join(
        [
            "Mnemora · proyecto proj-1 · 5 vigentes, 2 por revisar",
            f"[{expected_refs[0]}] constraint  No usar MongoDB",
            f"[{expected_refs[1]}] decision    PostgreSQL por pgvector (desde 2026-11)",
            f"[{expected_refs[2]}] gotcha      Cuidado con migraciones",
            f"[{expected_refs[3]}] fact        La base usa WAL",
            f"[{expected_refs[4]}] convention  Formato ISO",
            "Detalle: mnemora_memory get <id>",
        ]
    )
    assert index.current_count == 5
    assert index.candidate_count == 2
    assert [item.ref for item in index.items] == expected_refs
    assert all(item.memory_id for item in index.items)
    assert "candidato uno" not in index.text
    assert "candidato dos" not in index.text


def test_session_index_includes_only_approved_current_memories(
    connection: sqlite3.Connection, curator_service: CuratorService
) -> None:
    clock = MutableClock(datetime(2026, 6, 1, tzinfo=UTC))
    _ingest(curator_service, "approved current", key="current")
    _ingest(
        curator_service,
        "future approval",
        key="future",
        valid_from=datetime(2026, 12, 1, tzinfo=UTC),
    )
    current_id = connection.execute(
        "SELECT id FROM memory_items WHERE content_hash = ?", (content_hash("approved current"),)
    ).fetchone()[0]
    future_id = connection.execute(
        "SELECT id FROM memory_items WHERE content_hash = ?", (content_hash("future approval"),)
    ).fetchone()[0]
    assert current_id and future_id
    uncertain = _ingest(curator_service, "uncertain memory", key="uncertain", active=False)
    curator_service.mark_uncertain(uncertain.memory_id, actor="reviewer")
    deprecated = _ingest(curator_service, "deprecated memory", key="deprecated")
    curator_service.deprecate(deprecated.memory_id, actor="reviewer", reason="wrong")
    candidate = _ingest(curator_service, "pending candidate", key="candidate", active=False)
    _ingest(curator_service, "another pending candidate", key="candidate-2", active=False)

    index = _service(connection, clock).session_index(tenant_id="default", project_id="proj-1")

    assert index.current_count == 1
    assert index.candidate_count == 2
    assert "approved current" in index.text
    for excluded in (
        "future approval",
        "uncertain memory",
        "deprecated memory",
        "pending candidate",
    ):
        assert excluded not in index.text
    assert candidate.memory_id not in {item.memory_id for item in index.items}


def test_session_index_excludes_superseded_and_deleted_and_respects_delete_by_origin(
    connection: sqlite3.Connection, curator_service: CuratorService
) -> None:
    previous = _ingest(curator_service, "la base es MySQL", key="mysql", topic_key="database")
    replacement = curator_service.supersede(
        previous.memory_id,
        _request(
            "la base es PostgreSQL",
            key="pg",
            topic_key="database",
            observed_at=datetime(2026, 11, 1, tzinfo=UTC),
            session_id="session-2",
        ),
        since=datetime(2026, 11, 1, tzinfo=UTC),
        reason="migration",
        actor="reviewer",
        idempotency_key="to-pg",
    )
    index = _service(connection).session_index(tenant_id="default", project_id="proj-1")
    assert index.current_count == 1
    assert "la base es PostgreSQL" in index.text
    assert "MySQL" not in index.text

    kept = _ingest(curator_service, "kept by another evidence", key="keep", session_id="session-1")
    duplicate = IngestionGateway(curator_service).ingest(
        Observation(
            tenant_id="default",
            project_id="proj-1",
            memory_type=MemoryType.PROJECT_MEMORY,
            content="kept by another evidence",
            actor="developer",
            session_id="session-2",
            harness="pi",
            timestamp=NOW,
            event_type="observation",
            confidence=Confidence.HIGH,
            source_type="session",
            artifact_ref="artifact-other",
            evidence_refs=("artifact-other",),
            evidence_type="artifact",
            idempotency_key="duplicate-session-2",
        ),
        channel=IngestionChannel.AGENT_ADAPTER,
    )
    assert duplicate.created is False
    origin_only = _ingest(
        curator_service, "only session one", key="origin-only", session_id="session-1"
    )
    assert kept.memory_id and origin_only.memory_id

    curator_service.delete_by_origin(
        "session-1",
        actor="reviewer",
        reason="remove session",
        idempotency_key="origin-delete",
        tenant_id="default",
        project_id="proj-1",
    )

    after = _service(connection).session_index(tenant_id="default", project_id="proj-1")
    assert after.current_count == 2
    assert "kept by another evidence" in after.text
    assert "only session one" not in after.text
    assert replacement.new_memory_id in {item.memory_id for item in after.items}


def test_session_index_limit_is_1500_chars_and_drops_whole_items(
    connection: sqlite3.Connection, curator_service: CuratorService
) -> None:
    _ingest(curator_service, "restricción principal", key="constraint", kind=MemoryKind.CONSTRAINT)
    for position in range(20):
        _ingest(
            curator_service,
            f"elemento {position:02d} " + ("contenido largo " * 12),
            key=f"long-{position}",
        )

    index = _service(connection).session_index(tenant_id="default", project_id="proj-1")

    assert len(index.text) <= 1500
    assert index.text.startswith("Mnemora · proyecto proj-1 · 21 vigentes, 0 por revisar")
    assert index.text.endswith("Detalle: mnemora_memory get <id>")
    assert "restricción principal" in index.text
    assert len(index.text.splitlines()) == len(index.items) + 2
    for item in index.items:
        assert item.content in index.text
        assert f"[{item.ref}]" in index.text
    assert any(f"elemento {position:02d}" not in index.text for position in range(20))


def test_session_index_is_tenant_and_project_scoped_and_redacts_secrets(
    connection: sqlite3.Connection, curator_service: CuratorService
) -> None:
    _ingest(curator_service, "propio del proyecto", key="own")
    _ingest(curator_service, "otro proyecto", key="other-project", project_id="proj-2")
    _ingest(curator_service, "otro tenant", key="other-tenant", tenant_id="tenant-b")
    global_pref = _ingest(
        curator_service,
        "preferencia global",
        key="global-pref",
        project_id="*",
        memory_type=MemoryType.PERSONAL_GLOBAL_KNOWLEDGE,
        kind=MemoryKind.PREFERENCE,
    )
    secret_id = _ingest(curator_service, "texto legado", key="secret")
    connection.execute(
        "UPDATE memory_versions SET content = ? WHERE memory_id = ?",
        (f"nota con {SECRET} y linea\nnueva", secret_id.memory_id),
    )

    index = _service(connection).session_index(tenant_id="default", project_id="proj-1")

    assert "propio del proyecto" in index.text
    assert "otro proyecto" not in index.text
    assert "otro tenant" not in index.text
    assert "preferencia global" in index.text
    assert global_pref.memory_id in {item.memory_id for item in index.items}
    assert SECRET not in index.text
    assert "[REDACTED]" in index.text
    assert "linea nueva" in index.text
    assert "\nnota con" not in index.text


def test_tier2_auto_applied_reinforce_never_approves_candidates(
    connection: sqlite3.Connection,
) -> None:
    config = Tier2AutoApplyConfig.from_pairs([("default", "proj-1")])
    curator = CuratorService(SqliteMemoryUnitOfWork(connection), tier2_config=config)
    candidate = IngestionGateway(curator).ingest(
        Observation(
            tenant_id="default",
            project_id="proj-1",
            memory_type=MemoryType.PROJECT_MEMORY,
            content="candidate only",
            actor="developer",
            session_id="session-1",
            harness="pi",
            timestamp=NOW,
            event_type="observation",
            confidence=Confidence.HIGH,
            source_type="session",
            artifact_ref="artifact-candidate",
            evidence_refs=("artifact-candidate",),
            evidence_type="artifact",
            idempotency_key="candidate-key",
        ),
        channel=IngestionChannel.AGENT_ADAPTER,
    )
    row = connection.execute(
        "SELECT current_version_id FROM memory_items WHERE id = ?", (candidate.memory_id,)
    ).fetchone()
    assert row is not None and row[0] is not None
    proposal = curator.create_proposal(
        tenant_id="default",
        project_id="proj-1",
        origin=ProposalOrigin.AGENT,
        summary="reinforce candidate",
        actor="agent",
        operations=(
            ReinforceOperation(
                op="reinforce",
                memory_id=candidate.memory_id,
                version_id=str(row[0]),
                reason="extra evidence",
                excerpt="extra evidence",
            ),
        ),
    )
    assert proposal.status.value == "AUTO_APPLIED"
    state = connection.execute(
        "SELECT state FROM memory_items WHERE id = ?", (candidate.memory_id,)
    ).fetchone()
    assert state is not None and state[0] == "CANDIDATE"

    index = _service(connection).session_index(tenant_id="default", project_id="proj-1")
    assert index.current_count == 0
    assert index.candidate_count == 1
    assert "candidate only" not in index.text


def _settings(tmp_path: Path, *, session_index: bool) -> Settings:
    return Settings(
        database_path=tmp_path / f"session-index-api-{session_index}.db",
        sqlite_busy_timeout_ms=1000,
        allowed_hosts=["127.0.0.1", "localhost", "[::1]", "testserver"],
        session_index=session_index,
    )


def _approved_api(client: TestClient, content: str, *, key: str, **overrides: object) -> str:
    body = payload(content=content, idempotency_key=key, **overrides)
    created = client.post("/v1/memory/ingest", json=body)
    assert created.status_code == 201, created.text
    memory_id = str(created.json()["memory_id"])
    promoted = client.post(
        f"/v1/memory/{memory_id}/promote",
        params={"project_id": str(body["project_id"])},
        json={"actor": "reviewer", "reason": "review", "idempotency_key": f"promote-{key}"},
    )
    assert promoted.status_code == 200, promoted.text
    return memory_id


@pytest.mark.parametrize("session_index", [False, True])
def test_memory_detail_short_ref_respects_session_index_flag(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, session_index: bool
) -> None:
    settings = _settings(tmp_path, session_index=session_index)
    calls: list[tuple[str, str]] = []
    original = SqliteMemoryRetrievalRepository.resolve_session_index_ref

    def _spy(
        self,
        *,
        tenant_id: str,
        project_id: str,
        kind_initial: str,
        prefix: str,
    ):
        calls.append((tenant_id, project_id))
        return original(
            self,
            tenant_id=tenant_id,
            project_id=project_id,
            kind_initial=kind_initial,
            prefix=prefix,
        )

    monkeypatch.setattr(SqliteMemoryRetrievalRepository, "resolve_session_index_ref", _spy)
    with TestClient(create_app(settings), base_url="http://127.0.0.1") as client:
        project_id = _approved_api(
            client, "restricción real", key="flag-project", kind="constraint"
        )
        global_id = _approved_api(
            client,
            "preferencia global",
            key="flag-global",
            project_id="*",
            memory_type="PERSONAL_GLOBAL_KNOWLEDGE",
            kind="preference",
        )
        with app_connection(settings) as conn:
            index = _service(conn).session_index(tenant_id="default", project_id="proj-1")
        calls.clear()
        assert {item.memory_id for item in index.items} == {project_id, global_id}
        for item in index.items:
            response = client.get(f"/v1/memory/{item.ref}", params={"project_id": "proj-1"})
            if session_index:
                assert response.status_code == 200, response.text
                assert response.json()["memory_id"] == item.memory_id
            else:
                assert response.status_code == 404, response.text
                assert response.json() == {"detail": "memory not found"}
        real = client.get(f"/v1/memory/{project_id}", params={"project_id": "proj-1"})
        assert real.status_code == 200, real.text
        assert real.json()["memory_id"] == project_id
        assert bool(calls) is session_index


def test_session_index_api_is_off_by_default_and_enabled_by_setting(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert Settings.model_fields["session_index"].default is False
    monkeypatch.setenv("MNEMORA_SESSION_INDEX", "1")
    assert Settings(database_path=tmp_path / "env.db").session_index is True
    monkeypatch.delenv("MNEMORA_SESSION_INDEX")

    with TestClient(
        create_app(_settings(tmp_path, session_index=False)), base_url="http://127.0.0.1"
    ) as client:
        disabled = client.get("/v1/memory/session-index", params={"project_id": "proj-1"})
        assert disabled.status_code == 404
        assert disabled.json() == {"detail": "session index disabled"}

    with TestClient(
        create_app(_settings(tmp_path, session_index=True)), base_url="http://127.0.0.1"
    ) as client:
        created = client.post(
            "/v1/memory/ingest",
            json=payload(
                content="No usar MongoDB", idempotency_key="api-constraint", kind="constraint"
            ),
        )
        assert created.status_code == 201, created.text
        memory_id = created.json()["memory_id"]
        promoted = client.post(
            f"/v1/memory/{memory_id}/promote",
            params={"project_id": "proj-1"},
            json={"actor": "reviewer", "reason": "review", "idempotency_key": "promote-api"},
        )
        assert promoted.status_code == 200, promoted.text
        candidate = client.post(
            "/v1/memory/ingest",
            json=payload(content="candidato api", idempotency_key="api-candidate"),
        )
        assert candidate.status_code == 201, candidate.text

        first = client.get("/v1/memory/session-index", params={"project_id": "proj-1"})
        second = client.get("/v1/memory/session-index", params={"project_id": "proj-1"})
        assert first.status_code == 200, first.text
        assert first.json() == second.json()
        body = first.json()
        assert body["text"].startswith("Mnemora · proyecto proj-1 · 1 vigentes, 1 por revisar")
        assert body["current_count"] == 1
        assert body["candidate_count"] == 1
        assert body["items"][0]["memory_id"] == memory_id
        assert body["items"][0]["ref"] == f"c{memory_id[:6]}"

        detail_by_ref = client.get(
            f"/v1/memory/{body['items'][0]['ref']}", params={"project_id": "proj-1"}
        )
        assert detail_by_ref.status_code == 200, detail_by_ref.text
        assert detail_by_ref.json()["memory_id"] == memory_id
        foreign = client.get(
            "/v1/memory/session-index",
            params={"project_id": "proj-1", "tenant_id": "tenant-b"},
        )
        assert foreign.status_code == 403
        assert foreign.json() == {"detail": "tenant not allowed"}
        missing = client.get("/v1/memory/session-index")
        assert missing.status_code == 422
        assert (
            client.get(f"/v1/memory/{memory_id}", params={"project_id": "proj-1"}).status_code
            == 200
        )
        with app_connection(_settings(tmp_path, session_index=True)) as conn:
            count_row = conn.execute("SELECT COUNT(*) FROM memory_items").fetchone()
        assert count_row is not None and int(count_row[0]) == 2


def test_short_ref_is_stable_across_unrelated_add_approve_and_delete(
    connection: sqlite3.Connection, curator_service: CuratorService
) -> None:
    service = _service(connection, session_index_enabled=True)
    target = _ingest(
        curator_service, "No usar MongoDB", key="stable-target", kind=MemoryKind.CONSTRAINT
    )
    initial = service.session_index(tenant_id="default", project_id="proj-1")
    ref = next(item.ref for item in initial.items if item.memory_id == target.memory_id)
    assert ref == _short_ref(target.memory_id, MemoryKind.CONSTRAINT)

    def _target_ref() -> str:
        index = service.session_index(tenant_id="default", project_id="proj-1")
        return next(item.ref for item in index.items if item.memory_id == target.memory_id)

    unrelated = _ingest(curator_service, "memoria agregada", key="unrelated", active=False)
    assert _target_ref() == ref
    curator_service.promote(unrelated.memory_id, actor="reviewer", project_id="proj-1")
    assert _target_ref() == ref
    retrieved = service.get_by_id(ref, tenant_id="default", project_id="proj-1")
    assert retrieved is not None and retrieved.item.id == target.memory_id
    delete_with_consent(curator_service, unrelated.memory_id)
    assert _target_ref() == ref
    retrieved = service.get_by_id(ref, tenant_id="default", project_id="proj-1")
    assert retrieved is not None and retrieved.item.id == target.memory_id


def test_short_ref_to_deleted_or_superseded_memory_returns_404(tmp_path: Path) -> None:
    settings = _settings(tmp_path, session_index=True)
    with TestClient(create_app(settings), base_url="http://127.0.0.1") as client:
        deleted_id = _approved_api(client, "memoria temporal", key="deleted-ref")
        previous_id = _approved_api(
            client,
            "la base es MySQL",
            key="superseded-ref",
            kind="decision",
            topic_key="database",
        )
        with app_connection(settings) as conn:
            index = _service(conn).session_index(tenant_id="default", project_id="proj-1")
        refs = {item.memory_id: item.ref for item in index.items}
        deleted_ref = refs[deleted_id]
        previous_ref = refs[previous_id]
        superseded = client.post(
            f"/v1/memory/{previous_id}/supersede",
            params={"project_id": "proj-1"},
            json={
                "content": "la base es PostgreSQL",
                "kind": "decision",
                "topic_key": "database",
                "actor": "reviewer",
                "since": "2026-11-01T00:00:00+00:00",
                "reason": "migration",
                "idempotency_key": "supersede-ref",
            },
        )
        assert superseded.status_code == 200, superseded.text
        with app_connection(settings) as conn:
            delete_with_consent(CuratorService(SqliteMemoryUnitOfWork(conn)), deleted_id)
        for ref in (deleted_ref, previous_ref):
            response = client.get(f"/v1/memory/{ref}", params={"project_id": "proj-1"})
            assert response.status_code == 404, response.text
            assert response.json() == {"detail": "memory not found"}


def test_ambiguous_short_ref_returns_404_and_rendered_refs_extend(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = _settings(tmp_path, session_index=True)
    pending_ids = iter(
        [
            UUID("abcdef12-1111-4000-8000-000000000001"),
            UUID("abcdef21-2222-4000-8000-000000000002"),
        ]
    )
    armed: dict[str, UUID | None] = {"next": None}
    counter = {"value": 0}

    def fake_uuid4() -> UUID:
        if armed["next"] is not None:
            value = armed["next"]
            armed["next"] = None
            return value
        counter["value"] += 1
        return UUID(f"e0000000-0000-4000-8000-{counter['value']:012d}")

    monkeypatch.setattr(memory_entities, "uuid4", fake_uuid4)
    with TestClient(create_app(settings), base_url="http://127.0.0.1") as client:
        with app_connection(settings) as conn:
            curator = CuratorService(SqliteMemoryUnitOfWork(conn))
            armed["next"] = next(pending_ids)
            first = _ingest(
                curator,
                "primera restricción",
                key="amb-1",
                active=False,
                kind=MemoryKind.CONSTRAINT,
            )
            armed["next"] = next(pending_ids)
            second = _ingest(
                curator,
                "segunda restricción",
                key="amb-2",
                active=False,
                kind=MemoryKind.CONSTRAINT,
            )
            curator.promote(first.memory_id, actor="reviewer", project_id="proj-1")
            curator.promote(second.memory_id, actor="reviewer", project_id="proj-1")
            index = _service(conn).session_index(tenant_id="default", project_id="proj-1")
        refs = {item.memory_id: item.ref for item in index.items}
        assert refs[first.memory_id] == "cabcdef1"
        assert refs[second.memory_id] == "cabcdef2"
        ambiguous = client.get("/v1/memory/cabcdef", params={"project_id": "proj-1"})
        assert ambiguous.status_code == 404, ambiguous.text
        assert ambiguous.json() == {"detail": "memory not found"}
        for ref, memory_id in (
            (refs[first.memory_id], first.memory_id),
            (refs[second.memory_id], second.memory_id),
        ):
            response = client.get(f"/v1/memory/{ref}", params={"project_id": "proj-1"})
            assert response.status_code == 200, response.text
            assert response.json()["memory_id"] == memory_id


def test_session_index_counts_and_rows_share_one_read_snapshot(tmp_path: Path) -> None:
    database = tmp_path / "atomic-index.db"
    reader = connect(database, busy_timeout_ms=1000)
    writer = connect(database, busy_timeout_ms=1000)
    try:
        apply_migrations(reader)
        seed = CuratorService(SqliteMemoryUnitOfWork(reader))
        original = _ingest(seed, "memoria existente", key="existing")
        triggered = {"value": False}

        def interleave(sql: str) -> None:
            if not triggered["value"] and "COUNT(*)" in sql and "state = 'CANDIDATE'" in sql:
                triggered["value"] = True
                concurrent = CuratorService(SqliteMemoryUnitOfWork(writer))
                _ingest(concurrent, "memoria concurrente", key="concurrent")

        reader.set_trace_callback(interleave)
        index = _service(reader).session_index(tenant_id="default", project_id="proj-1")
        reader.set_trace_callback(None)

        assert triggered["value"] is True
        assert index.current_count == 1
        assert index.candidate_count == 0
        assert [item.memory_id for item in index.items] == [original.memory_id]
        assert "memoria concurrente" not in index.text
        assert index.text.startswith("Mnemora · proyecto proj-1 · 1 vigentes, 0 por revisar")
        assert len(index.items) == 1
    finally:
        reader.close()
        writer.close()
