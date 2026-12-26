"""Behavior tests for constraint scope terms, Advisor veto and global scope (T11 part B)."""

from __future__ import annotations

import json
import shutil
import sqlite3
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from memory_api_support import connection as app_connection
from memory_api_support import counts, payload
from mnemora.api import create_app
from mnemora.config.settings import Settings
from mnemora.infra.sqlite.connection import connect
from mnemora.infra.sqlite.migrations import MIGRATIONS_DIR, apply_migrations
from mnemora.memory.kinds import normalize_applies_to_terms

ALL_MIGRATIONS = tuple(sorted(path.name for path in MIGRATIONS_DIR.glob("*.sql")))
SECRET_TERM = "sk-abcdefghijklmnopqrstuvwx"


@pytest.fixture
def client(tmp_settings: Settings) -> Iterator[TestClient]:
    app = create_app(tmp_settings)
    with TestClient(app, base_url="http://127.0.0.1") as test_client:
        yield test_client


def _ingest(
    client: TestClient,
    content: str,
    *,
    key: str,
    project_id: str = "proj-1",
    memory_type: str = "PROJECT_MEMORY",
    kind: str | None = None,
    applies_to: object | None = None,
    topic_key: str | None = None,
    valid_from: str | None = None,
) -> dict[str, object]:
    body = payload(
        content=content,
        idempotency_key=key,
        project_id=project_id,
        memory_type=memory_type,
    )
    if kind is not None:
        body["kind"] = kind
    if applies_to is not None:
        body["applies_to"] = applies_to
    if topic_key is not None:
        body["topic_key"] = topic_key
    if valid_from is not None:
        body["valid_from"] = valid_from
    response = client.post("/v1/memory/ingest", json=body)
    assert response.status_code == 201, response.text
    return response.json()


def _promote(client: TestClient, memory_id: str, *, project_id: str = "proj-1") -> None:
    response = client.post(
        f"/v1/memory/{memory_id}/promote",
        params={"project_id": project_id},
        json={
            "actor": "reviewer",
            "reason": "reviewed",
            "idempotency_key": f"promote-{memory_id}",
        },
    )
    assert response.status_code == 200, response.text


def _active(
    client: TestClient,
    content: str,
    *,
    key: str,
    project_id: str = "proj-1",
    memory_type: str = "PROJECT_MEMORY",
    kind: str | None = None,
    applies_to: object | None = None,
    topic_key: str | None = None,
) -> tuple[str, dict[str, object]]:
    body = _ingest(
        client,
        content,
        key=key,
        project_id=project_id,
        memory_type=memory_type,
        kind=kind,
        applies_to=applies_to,
        topic_key=topic_key,
    )
    memory_id = str(body["memory_id"])
    _promote(client, memory_id, project_id=project_id)
    return memory_id, body


def test_constraint_kind_and_applies_to_round_trip(
    client: TestClient, tmp_settings: Settings
) -> None:
    memory_id, body = _active(
        client,
        "never use mongodb in this project",
        key="constraint-mongo",
        kind="constraint",
        applies_to=["mongodb"],
        topic_key="db-policy",
    )

    assert body["suggested_kind"] == "constraint"
    with app_connection(tmp_settings) as conn:
        row = conn.execute(
            "SELECT kind, applies_to, json_valid(applies_to) AS valid FROM memory_items "
            "WHERE id = ?",
            (memory_id,),
        ).fetchone()
    assert row is not None
    assert row["kind"] == "constraint"
    assert json.loads(str(row["applies_to"])) == ["mongodb"]
    assert int(row["valid"]) == 1

    history = client.get(
        "/v1/memory/history",
        params={"topic_key": "db-policy", "project_id": "proj-1"},
    )
    assert history.status_code == 200, history.text
    entry = history.json()["entries"][0]
    assert entry["kind"] == "constraint"
    assert entry["applies_to"] == ["mongodb"]
    assert entry["suggested_kind"] == "constraint"

    context = client.post(
        "/v1/context/build",
        json={
            "project_id": "proj-1",
            "query": "mongodb",
            "channels": {"lexical": True, "semantic": False, "code": False},
        },
    )
    assert context.status_code == 200, context.text
    sections = context.json()["package"]["items_by_section"]
    assert [item["provenance"]["memory_id"] for item in sections["CONSTRAINT"]] == [memory_id]
    constraint = sections["CONSTRAINT"][0]
    assert constraint["scope"] == "project"
    assert constraint["applies_to"] == ["mongodb"]
    assert "[project]" in constraint["text"]
    assert "[applies_to: mongodb]" in constraint["text"]
    assert "never use mongodb in this project" in constraint["text"]


def test_keywords_only_suggest_kind_and_never_change_the_stored_kind(
    client: TestClient, tmp_settings: Settings
) -> None:
    memory_id, body = _active(
        client,
        "always validate input before writing",
        key="keyword-suggestion",
        kind="fact",
        topic_key="input-validation",
    )

    assert body["suggested_kind"] == "constraint"
    with app_connection(tmp_settings) as conn:
        row = conn.execute("SELECT kind FROM memory_items WHERE id = ?", (memory_id,)).fetchone()
    assert row is not None and row["kind"] == "fact"

    history = client.get(
        "/v1/memory/history",
        params={"topic_key": "input-validation", "project_id": "proj-1"},
    )
    entry = history.json()["entries"][0]
    assert entry["kind"] == "fact"
    assert entry["suggested_kind"] == "constraint"

    context = client.post(
        "/v1/context/build",
        json={
            "project_id": "proj-1",
            "query": "validate input",
            "channels": {"lexical": True, "semantic": False, "code": False},
        },
    )
    assert context.status_code == 200, context.text
    sections = context.json()["package"]["items_by_section"]
    assert "CONSTRAINT" not in sections
    assert [item["provenance"]["memory_id"] for item in sections["MEMORY"]] == [memory_id]

    plain = _ingest(client, "wal mode keeps writes durable", key="plain-fact")
    assert plain["suggested_kind"] is None


@pytest.mark.parametrize(
    "applies_to",
    [
        ["t1", "t2", "t3", "t4", "t5", "t6", "t7", "t8", "t9"],
        ["x" * 65],
        ["   "],
        ["ok", SECRET_TERM],
    ],
)
def test_applies_to_validation_and_secret_filter_write_nothing(
    client: TestClient,
    tmp_settings: Settings,
    applies_to: list[str],
) -> None:
    response = client.post(
        "/v1/memory/ingest",
        json=payload(
            content="constraint with invalid scope",
            idempotency_key="invalid-applies-to",
            kind="constraint",
            applies_to=applies_to,
        ),
    )

    assert response.status_code == 422, response.text
    assert all(count == 0 for count in counts(tmp_settings).values())


def test_supersede_accepts_applies_to_and_history_shows_it(
    client: TestClient, tmp_settings: Settings
) -> None:
    previous_id, _ = _active(
        client,
        "never use mysql for new services",
        key="constraint-mysql",
        kind="constraint",
        applies_to=["mysql"],
        topic_key="db-policy",
    )
    superseded = client.post(
        f"/v1/memory/{previous_id}/supersede",
        params={"project_id": "proj-1"},
        json=payload(
            content="never use oracle for new services",
            idempotency_key="constraint-oracle",
            kind="constraint",
            applies_to=["oracle"],
            topic_key="db-policy",
            since="2026-11-15T12:00:00+00:00",
            reason="policy change",
            actor="reviewer",
        ),
    )
    assert superseded.status_code == 200, superseded.text
    new_id = superseded.json()["new_memory_id"]

    history = client.get(
        "/v1/memory/history",
        params={"topic_key": "db-policy", "project_id": "proj-1"},
    )
    assert history.status_code == 200, history.text
    entries = history.json()["entries"]
    by_id = {entry["memory_id"]: entry for entry in entries}
    assert by_id[previous_id]["applies_to"] == ["mysql"]
    assert by_id[new_id]["applies_to"] == ["oracle"]


def test_supersede_rejects_secret_shaped_applies_to_without_writes(
    client: TestClient, tmp_settings: Settings
) -> None:
    previous_id, _ = _active(client, "never use mysql", key="m", topic_key="db")
    _active(client, "never use redis", key="s")
    params = {"topic_key": "db", "project_id": "proj-1"}
    history = client.get("/v1/memory/history", params=params)
    assert history.status_code == 200, history.text
    counts_before = counts(tmp_settings)
    query = "SELECT * FROM memory_items ORDER BY id"
    with app_connection(tmp_settings) as conn:
        rows_before = [tuple(row) for row in conn.execute(query)]

    for term in (
        "AKIAIOSFODNN7EXAMPLE",
        "password=hunter2hunter2",
        "".join(chr(ord(char) + 0xFEE0) for char in "AKIAIOSFODNN7EXAMPLE"),
        "contrasen\u0303a=hunter2hunter2",
    ):
        with pytest.raises(ValueError):
            normalize_applies_to_terms([term])
        response = client.post(
            f"/v1/memory/{previous_id}/supersede",
            params={"project_id": "proj-1"},
            json=payload(
                content="never use oracle",
                idempotency_key="k",
                applies_to=[term],
                since="2026-11-15T12:00:00+00:00",
                reason="r",
                actor="a",
            ),
        )
        assert response.status_code == 422, response.text

    assert counts(tmp_settings) == counts_before
    with app_connection(tmp_settings) as conn:
        rows_after = [tuple(row) for row in conn.execute(query)]
    assert rows_after == rows_before
    assert client.get("/v1/memory/history", params=params).json() == history.json()


def test_advisor_vetoes_alternative_by_constraint_applies_to(
    client: TestClient, tmp_settings: Settings
) -> None:
    constraint_id, _ = _active(
        client,
        "never use mongodb in this project",
        key="advisor-constraint",
        kind="constraint",
        applies_to=["mongodb"],
    )
    _active(client, "mongodb driver is popular", key="mongo-popular")
    _active(client, "mongodb tutorial link", key="mongo-tutorial")
    _active(client, "postgresql installed", key="postgres-installed")

    response = client.post(
        "/v1/advisor/evaluate",
        json={
            "project_id": "proj-1",
            "question": "Which database?",
            "alternatives": [
                {"id": "mongodb", "title": "MongoDB", "description": "Use MongoDB"},
                {"id": "postgresql", "title": "PostgreSQL", "description": "Use PostgreSQL"},
            ],
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    dictamen = body["dictamen"]
    assert body["intervention_level"] == "OBJECTION"
    assert "recommend mongodb" not in dictamen["recommendation"]
    assert dictamen["recommendation"].startswith("recommend postgresql")
    mongo = next(
        item for item in dictamen["alternatives_considered"] if item["alternative_id"] == "mongodb"
    )
    assert mongo["opposing_evidence_refs"]
    assert any(
        constraint_id in risk and "never use mongodb in this project" in risk
        for risk in mongo["risks"]
    )


def test_advisor_reports_insufficient_evidence_when_every_alternative_is_vetoed(
    client: TestClient, tmp_settings: Settings
) -> None:
    constraint_id, _ = _active(
        client,
        "never use mongodb in this project",
        key="all-veto-constraint",
        kind="constraint",
        applies_to=["mongodb"],
    )
    _active(client, "mongodb driver is popular", key="all-veto-popular")

    response = client.post(
        "/v1/advisor/evaluate",
        json={
            "project_id": "proj-1",
            "question": "Which database?",
            "alternatives": [{"id": "mongodb", "title": "MongoDB", "description": "Use MongoDB"}],
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    dictamen = body["dictamen"]
    assert body["intervention_level"] == "OBJECTION"
    assert dictamen["recommendation"].startswith("insufficient evidence to recommend")
    mongo = dictamen["alternatives_considered"][0]
    assert any(
        constraint_id in risk and "never use mongodb in this project" in risk
        for risk in mongo["risks"]
    )


def test_advisor_constraint_without_applies_to_falls_back_to_term_overlap(
    client: TestClient, tmp_settings: Settings
) -> None:
    constraint_id, _ = _active(
        client,
        "never use mongodb",
        key="fallback-constraint",
        kind="constraint",
    )

    response = client.post(
        "/v1/advisor/evaluate",
        json={
            "project_id": "proj-1",
            "question": "Which database?",
            "alternatives": [{"id": "mongodb", "title": "MongoDB", "description": "Use MongoDB"}],
        },
    )
    assert response.status_code == 200, response.text
    dictamen = response.json()["dictamen"]
    mongo = dictamen["alternatives_considered"][0]
    assert mongo["opposing_evidence_refs"]
    assert any(constraint_id in entry for entry in dictamen["evidence_and_sources"])


def test_search_context_and_advisor_include_global_active_memories_only(
    client: TestClient, tmp_settings: Settings
) -> None:
    global_id, _ = _active(
        client,
        "prefer concise answers in this workspace",
        key="global-pref",
        project_id="*",
        memory_type="PERSONAL_GLOBAL_KNOWLEDGE",
    )
    project_id, _ = _active(
        client,
        "concise answers help this project",
        key="project-pref",
    )
    other_id, _ = _active(
        client,
        "concise answers belong to another project",
        key="other-project-pref",
        project_id="proj-2",
    )
    candidate_global = _ingest(
        client,
        "concise answers candidate global note",
        key="global-candidate",
        project_id="*",
        memory_type="USER_MEMORY",
    )["memory_id"]

    search = client.get(
        "/v1/memory/search",
        params={"q": "concise answers", "project_id": "proj-1"},
    )
    assert search.status_code == 200, search.text
    results = search.json()["results"]
    by_id = {item["memory_id"]: item for item in results}
    assert set(by_id) == {global_id, project_id}
    assert by_id[global_id]["scope"] == "global"
    assert by_id[global_id]["project_id"] == "*"
    assert by_id[project_id]["scope"] == "project"
    assert other_id not in by_id

    context = client.post(
        "/v1/context/build",
        json={
            "project_id": "proj-1",
            "query": "concise answers",
            "channels": {"lexical": True, "semantic": False, "code": False},
        },
    )
    assert context.status_code == 200, context.text
    items = [
        item
        for section in context.json()["package"]["items_by_section"].values()
        for item in section
    ]
    by_memory = {
        item["provenance"]["memory_id"]: item
        for item in items
        if item["provenance"]["memory_id"] is not None
    }
    assert {global_id, project_id} <= set(by_memory)
    assert other_id not in by_memory
    assert str(candidate_global) not in by_memory
    assert by_memory[global_id]["scope"] == "global"
    assert "[global]" in by_memory[global_id]["text"]
    assert by_memory[project_id]["scope"] == "project"
    assert "[project]" in by_memory[project_id]["text"]

    advisor = client.post(
        "/v1/advisor/evaluate",
        json={
            "project_id": "proj-1",
            "question": "Should we prefer concise answers?",
            "alternatives": [
                {"id": "concise", "title": "Concise answers", "description": "Prefer concise"}
            ],
        },
    )
    assert advisor.status_code == 200, advisor.text
    evidence_lines = advisor.json()["dictamen"]["evidence_and_sources"]
    assert any(global_id in line for line in evidence_lines)
    assert not any(other_id in line for line in evidence_lines)


def test_memory_applies_to_migration_proves_on_populated_v15_database(tmp_path: Path) -> None:
    base_dir = tmp_path / "base-migrations-0015"
    base_dir.mkdir()
    for name in ALL_MIGRATIONS:
        if name[:4] <= "0015":
            shutil.copyfile(MIGRATIONS_DIR / name, base_dir / name)
    connection = connect(tmp_path / "upgrade.db", busy_timeout_ms=1000)
    try:
        base_state = apply_migrations(connection, migrations_dir=base_dir)
        assert base_state.latest_version == 15
        connection.execute(
            """
            INSERT INTO memory_items (
                id, tenant_id, project_id, memory_type, state, confidence, content_hash,
                current_version_id, created_at, updated_at, kind
            ) VALUES (
                'memory-1', 'default', 'proj-1', 'PROJECT_MEMORY', 'ACTIVE', 'HIGH',
                'hash-1', NULL, '2026-01-02T03:04:05+00:00',
                '2026-01-02T03:04:05+00:00', 'constraint'
            )
            """
        )

        state = apply_migrations(connection)

        assert state.applied_count == 24
        assert state.latest_version == 24
        assert state.latest_name == "code_extractor_version"
        integrity = [tuple(row) for row in connection.execute("PRAGMA integrity_check").fetchall()]
        assert integrity == [("ok",)]
        row = connection.execute(
            "SELECT applies_to FROM memory_items WHERE id = 'memory-1'"
        ).fetchone()
        assert row is not None and row[0] is None
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                "UPDATE memory_items SET applies_to = 'not-json' WHERE id = 'memory-1'"
            )
        connection.execute(
            "UPDATE memory_items SET applies_to = '[\"mongodb\"]' WHERE id = 'memory-1'"
        )
    finally:
        connection.close()
