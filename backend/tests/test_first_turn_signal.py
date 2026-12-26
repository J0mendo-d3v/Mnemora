"""Behavior tests for the read-only first-turn signal counts route (W6, S7)."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from code_api_support import register_and_index
from memory_api_support import connection, payload
from mnemora.api import create_app
from mnemora.config.settings import Settings
from mnemora.curator.service import CuratorService
from mnemora.infra.sqlite.memory_uow import SqliteMemoryUnitOfWork

SHA_A = "a" * 64
SHA_B = "b" * 64
APP_PY = "def run() -> int:\n    return 1\n"
CHANGED_APP_PY = "def run() -> int:\n    return 2\n"
OTHER_PY = "def other() -> int:\n    return 1\n"


@pytest.fixture
def client(tmp_settings: Settings) -> Iterator[TestClient]:
    app = create_app(tmp_settings)
    with TestClient(app, base_url="http://127.0.0.1") as test_client:
        yield test_client


def _write_files(root: Path, *, app_py: str = APP_PY) -> None:
    files = {
        "pkg/__init__.py": "",
        "pkg/app.py": app_py,
        "pkg/other.py": OTHER_PY,
    }
    for name, content in files.items():
        target = root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")


def _index_project(
    client: TestClient,
    settings: Settings,
    *,
    project: str = "proj-1",
    app_py: str = APP_PY,
) -> Path:
    root = settings.database_path.parent / f"{project}-src"
    _write_files(root, app_py=app_py)
    register_and_index(client, project_id=project, root=root, languages=["python"])
    return root


def _indexed_sha(settings: Settings, *, project: str = "proj-1", path: str = "pkg/app.py") -> str:
    with connection(settings) as conn:
        row = conn.execute(
            "SELECT sha256 FROM code_files WHERE project_id = ? AND relative_path = ?",
            (project, path),
        ).fetchone()
    assert row is not None
    return str(row[0])


def _approved_memory(
    client: TestClient,
    content: str,
    *,
    key: str,
    project: str = "proj-1",
    kind: str = "convention",
) -> str:
    body = payload(
        content=content,
        idempotency_key=key,
        project_id=project,
        kind=kind,
    )
    created = client.post("/v1/memory/ingest", json=body)
    assert created.status_code == 201, created.text
    memory_id = str(created.json()["memory_id"])
    promoted = client.post(
        f"/v1/memory/{memory_id}/promote",
        params={"project_id": project},
        json={"actor": "reviewer", "reason": "review", "idempotency_key": f"promote-{key}"},
    )
    assert promoted.status_code == 200, promoted.text
    return memory_id


def _candidate_memory(
    client: TestClient,
    content: str,
    *,
    key: str,
    project: str = "proj-1",
) -> str:
    created = client.post(
        "/v1/memory/ingest",
        json=payload(content=content, idempotency_key=key, project_id=project, kind="convention"),
    )
    assert created.status_code == 201, created.text
    return str(created.json()["memory_id"])


def _anchor(
    settings: Settings,
    memory_id: str,
    *,
    project: str = "proj-1",
    path: str = "pkg/app.py",
    sha: str = SHA_A,
    tenant: str = "default",
) -> None:
    with connection(settings) as conn:
        curator = CuratorService(SqliteMemoryUnitOfWork(conn))
        curator.add_anchor(
            memory_id,
            relative_path=path,
            file_sha256=sha,
            tenant_id=tenant,
            project_id=project,
        )


def _proposal(
    client: TestClient,
    *,
    content: str,
    key: str,
    project: str = "proj-1",
) -> dict[str, Any]:
    body: dict[str, object] = {
        "project_id": project,
        "origin": "agent",
        "summary": f"draft {key}",
        "actor": "agent-1",
        "operations": [{"op": "create", "content": content, "kind": "fact"}],
    }
    created = client.post("/v1/memory/proposals", json=body)
    assert created.status_code == 201, created.text
    return dict(created.json())


def _set_validity(
    settings: Settings,
    memory_id: str,
    *,
    valid_from: str | None = None,
    valid_to: str | None = None,
    project: str = "proj-1",
    tenant: str = "default",
) -> None:
    with connection(settings) as conn:
        conn.execute(
            "UPDATE memory_items SET valid_from = ?, valid_to = ? "
            "WHERE id = ? AND tenant_id = ? AND project_id = ?",
            (valid_from, valid_to, memory_id, tenant, project),
        )


def _get(client: TestClient, **params: object):
    return client.get("/v1/memory/first-turn", params={"project_id": "proj-1", **params})


def _snapshot(settings: Settings) -> dict[str, list[tuple[object, ...]]]:
    with connection(settings) as conn:
        names = [
            str(row[0])
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table' "
                "AND (name LIKE 'memory_%' OR name LIKE 'code_%' OR name LIKE 'audit_%' "
                "OR name LIKE 'spend_%') ORDER BY name"
            ).fetchall()
        ]
        return {
            name: sorted(tuple(row) for row in conn.execute(f"SELECT * FROM {name}").fetchall())
            for name in names
        }


def test_route_returns_zero_counts_for_an_empty_project(
    client: TestClient, tmp_settings: Settings
) -> None:
    _index_project(client, tmp_settings)

    response = _get(client)

    assert response.status_code == 200, response.text
    assert response.json() == {
        "tenant_id": "default",
        "project_id": "proj-1",
        "pending_proposals": 0,
        "changed_anchored_memories": 0,
    }


def test_route_counts_pending_proposals_and_approved_memories_with_changed_anchors(
    client: TestClient, tmp_settings: Settings
) -> None:
    _index_project(client, tmp_settings)
    current_sha = _indexed_sha(tmp_settings)
    _proposal(client, content="pending one", key="pending-1")
    _proposal(client, content="pending two", key="pending-2")
    rejected = _proposal(client, content="rejected one", key="rejected-1")
    decided = client.post(
        f"/v1/memory/proposals/{rejected['id']}/reject",
        params={"project_id": "proj-1"},
        json={"actor": "reviewer", "reason": "no", "idempotency_key": "reject-1"},
    )
    assert decided.status_code == 200, decided.text

    matching = _approved_memory(client, "uses the loader", key="matching")
    _anchor(tmp_settings, matching, sha=current_sha)
    changed = _approved_memory(client, "uses the old loader", key="changed")
    _anchor(tmp_settings, changed, sha=SHA_B)
    missing_file = _approved_memory(client, "anchored to a removed file", key="missing")
    _anchor(tmp_settings, missing_file, path="pkg/gone.py", sha=SHA_B)
    candidate = _candidate_memory(client, "candidate with old anchor", key="candidate")
    _anchor(tmp_settings, candidate, sha=SHA_B)
    other_project = _approved_memory(client, "other project", key="other-project", project="proj-2")
    _anchor(tmp_settings, other_project, project="proj-2", sha=SHA_B)
    _proposal(client, content="other project pending", key="other-pending", project="proj-2")
    with connection(tmp_settings) as conn:
        conn.execute(
            "INSERT INTO memory_items (id, tenant_id, project_id, memory_type, state, "
            "confidence, content_hash, current_version_id, created_at, updated_at) "
            "VALUES ('foreign-mem', 'tenant-b', 'proj-1', 'PROJECT_MEMORY', 'ACTIVE', "
            "'HIGH', ?, NULL, '2026-01-01T00:00:00.000000+00:00', "
            "'2026-01-01T00:00:00.000000+00:00')",
            ("c" * 64,),
        )
        conn.execute(
            "INSERT INTO memory_anchors (memory_id, tenant_id, project_id, relative_path, "
            "qualified_name, file_sha256, created_at) "
            "VALUES ('foreign-mem', 'tenant-b', 'proj-1', 'pkg/app.py', '', ?, "
            "'2026-01-01T00:00:00.000000+00:00')",
            (SHA_B,),
        )

    response = _get(client)

    assert response.status_code == 200, response.text
    assert response.json() == {
        "tenant_id": "default",
        "project_id": "proj-1",
        "pending_proposals": 2,
        "changed_anchored_memories": 2,
    }
    foreign = _get(client, tenant_id="tenant-b")
    assert foreign.status_code == 403
    assert foreign.json() == {"detail": "tenant not allowed"}


def test_route_follows_indexed_code_changes_and_excludes_inactive_memories(
    client: TestClient, tmp_settings: Settings
) -> None:
    root = _index_project(client, tmp_settings)
    matching = _approved_memory(client, "uses the loader", key="matching")
    _anchor(tmp_settings, matching, sha=_indexed_sha(tmp_settings))
    previous = _approved_memory(client, "la base es MySQL", key="previous", kind="decision")
    _anchor(tmp_settings, previous, sha=SHA_B)
    deprecated = _approved_memory(client, "obsolete convention", key="deprecated")
    _anchor(tmp_settings, deprecated, sha=SHA_B)
    with connection(tmp_settings) as conn:
        CuratorService(SqliteMemoryUnitOfWork(conn)).deprecate(
            deprecated, actor="reviewer", reason="obsolete"
        )
    assert _get(client).json()["changed_anchored_memories"] == 1

    (root / "pkg/app.py").write_text(CHANGED_APP_PY, encoding="utf-8")
    synced = client.post("/v1/projects/proj-1/code/sync")
    assert synced.status_code == 200, synced.text
    assert _indexed_sha(tmp_settings) != _indexed_sha(tmp_settings, path="pkg/other.py")
    assert _get(client).json()["changed_anchored_memories"] == 2

    replacement = client.post(
        f"/v1/memory/{previous}/supersede",
        params={"project_id": "proj-1"},
        json={
            "content": "la base es PostgreSQL",
            "kind": "decision",
            "actor": "reviewer",
            "since": "2026-11-01T00:00:00+00:00",
            "reason": "migration",
            "idempotency_key": "supersede-old",
        },
    )
    assert replacement.status_code == 200, replacement.text
    assert _get(client).json()["changed_anchored_memories"] == 1


def test_route_counts_only_approved_memories_currently_valid_at_read_time(
    client: TestClient, tmp_settings: Settings
) -> None:
    _index_project(client, tmp_settings)
    future = _approved_memory(client, "future convention", key="future")
    _anchor(tmp_settings, future, sha=SHA_B)
    _set_validity(tmp_settings, future, valid_from="2999-01-01T00:00:00.000000+00:00")
    closed_later = _approved_memory(client, "still valid convention", key="closed-later")
    _anchor(tmp_settings, closed_later, sha=SHA_B)
    _set_validity(tmp_settings, closed_later, valid_to="2999-01-01T00:00:00.000000+00:00")
    expired = _approved_memory(client, "expired convention", key="expired")
    _anchor(tmp_settings, expired, sha=SHA_B)
    _set_validity(
        tmp_settings,
        expired,
        valid_from="2000-01-01T00:00:00.000000+00:00",
        valid_to="2001-01-01T00:00:00.000000+00:00",
    )

    response = _get(client)

    assert response.status_code == 200, response.text
    assert response.json()["changed_anchored_memories"] == 1


def test_route_is_read_only_and_leaves_every_table_unchanged(
    client: TestClient, tmp_settings: Settings
) -> None:
    _index_project(client, tmp_settings)
    memory_id = _approved_memory(client, "uses the old loader", key="changed")
    _anchor(tmp_settings, memory_id, sha=SHA_B)
    _proposal(client, content="pending one", key="pending-1")
    before = _snapshot(tmp_settings)

    first = _get(client)
    second = _get(client)

    assert first.status_code == 200 and second.status_code == 200
    assert first.json() == second.json()
    assert _snapshot(tmp_settings) == before


def test_route_requires_authentication_and_a_project_scope(tmp_path: Path) -> None:
    token = "fixture-api-token-1234"
    settings = Settings(
        database_path=tmp_path / "auth.db",
        sqlite_busy_timeout_ms=1000,
        api_token=token,
        allowed_hosts=["127.0.0.1", "localhost", "[::1]", "testserver"],
    )
    app = create_app(settings)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        unauthorized = client.get("/v1/memory/first-turn", params={"project_id": "proj-1"})
        assert unauthorized.status_code == 401
        assert unauthorized.json() == {"detail": "authentication required"}

        missing_project = client.get(
            "/v1/memory/first-turn",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert missing_project.status_code == 422

        authorized = client.get(
            "/v1/memory/first-turn",
            params={"project_id": "proj-1"},
            headers={"Authorization": f"Bearer {token}"},
        )
        assert authorized.status_code == 200, authorized.text
        assert authorized.json()["pending_proposals"] == 0


@contextmanager
def _hold_write_lock(settings: Settings) -> Iterator[None]:
    connection_ = sqlite3.connect(settings.database_path, isolation_level=None, timeout=0.05)
    try:
        connection_.execute("PRAGMA locking_mode = EXCLUSIVE")
        connection_.execute("BEGIN IMMEDIATE")
        yield
    finally:
        with suppress(sqlite3.OperationalError):
            connection_.execute("ROLLBACK")
        with suppress(sqlite3.OperationalError):
            connection_.execute("PRAGMA locking_mode = NORMAL")
        connection_.close()


def test_route_maps_sqlite_lock_to_503_with_retry_after(tmp_path: Path) -> None:
    settings = Settings(database_path=tmp_path / "lock.db", sqlite_busy_timeout_ms=50)
    app = create_app(settings)
    with TestClient(app, base_url="http://127.0.0.1") as client, _hold_write_lock(settings):
        response = _get(client)

    assert response.status_code == 503, response.text
    assert response.json() == {"detail": "memory storage is busy; retry later"}
    assert response.headers["Retry-After"] == "1"
