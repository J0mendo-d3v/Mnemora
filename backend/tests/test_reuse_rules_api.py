"""HTTP acceptance tests for reuse-rule proposals, staleness and duplicate hints (S5)."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from code_api_support import register_and_index
from mnemora.api import create_app
from mnemora.config.settings import Settings
from mnemora.infra.sqlite.connection import connect

SECRET = "sk-abcdefghijklmnopqrstuvwx"
HUMAN = "fixture-human-token-1234"
STALE_MARKER = "revisar: el código cambió"
SYMBOL_MISSING = "symbol_missing"

AVATARS_PY = """\
def load_avatar(user_id: str) -> bytes:
    return b""
"""

LEGACY_AVATARS_PY = """\
def load_avatar(uid: str) -> bytes:
    return b""
"""

OTHER_PY = """\
def load_avatar(user_id: str, size: int) -> bytes:
    return b""
"""


@pytest.fixture
def client(tmp_settings: Settings) -> Iterator[TestClient]:
    app = create_app(tmp_settings)
    with TestClient(app, base_url="http://127.0.0.1") as test_client:
        yield test_client


def _write_project(root: Path, *, avatars: str = AVATARS_PY) -> Path:
    files = {
        "pkg/__init__.py": "",
        "pkg/avatars.py": avatars,
        "pkg/legacy/__init__.py": "",
        "pkg/legacy/avatars.py": LEGACY_AVATARS_PY,
        "pkg/other.py": OTHER_PY,
    }
    for name, content in files.items():
        target = root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
    return root


def _indexed_project(client: TestClient, settings: Settings, *, project: str = "demo") -> Path:
    root = settings.database_path.parent / f"{project}-src"
    _write_project(root)
    register_and_index(
        client,
        project_id=project,
        root=root,
        languages=["python"],
    )
    return root


def _rule_body(**overrides: object) -> dict[str, object]:
    body: dict[str, object] = {
        "project_id": "demo",
        "domain_label": "avatars",
        "entry_path": "pkg/avatars.py",
        "symbol": "pkg.avatars.load_avatar",
        "guidance": "reuse this loader for user avatars",
        "actor": "agent-1",
    }
    body.update(overrides)
    return body


def _snapshot(settings: Settings) -> dict[str, list[tuple[object, ...]]]:
    conn = connect(settings.database_path, busy_timeout_ms=1000)
    try:
        names = [
            str(row[0])
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table' "
                "AND (name LIKE 'memory_%' OR name LIKE 'audit_%' OR name LIKE 'code_%') "
                "ORDER BY name"
            ).fetchall()
        ]
        return {
            name: sorted(tuple(row) for row in conn.execute(f"SELECT * FROM {name}").fetchall())
            for name in names
        }
    finally:
        conn.close()


def _count(settings: Settings, table: str, where: str = "", params: tuple[object, ...] = ()) -> int:
    conn = connect(settings.database_path, busy_timeout_ms=1000)
    try:
        sql = f"SELECT COUNT(*) FROM {table}"
        if where:
            sql += f" WHERE {where}"
        row = conn.execute(sql, params).fetchone()
        assert row is not None
        return int(row[0])
    finally:
        conn.close()


def _apply_and_promote(
    client: TestClient,
    proposal_id: str,
    *,
    project: str = "demo",
    headers: dict[str, str] | None = None,
) -> str:
    applied = client.post(
        f"/v1/memory/proposals/{proposal_id}/apply",
        params={"project_id": project},
        json={"actor": "reviewer", "idempotency_key": f"apply-{proposal_id}"},
        headers=headers,
    )
    assert applied.status_code == 200, applied.text
    memory_id = str(applied.json()["changed_memory_ids"][0])
    promoted = client.post(
        f"/v1/memory/{memory_id}/promote",
        params={"project_id": project},
        json={
            "actor": "reviewer",
            "reason": "activate reuse rule",
            "idempotency_key": f"promote-{proposal_id}",
        },
        headers=headers,
    )
    assert promoted.status_code == 200, promoted.text
    assert promoted.json()["state"] == "ACTIVE"
    return memory_id


def _context_memory_texts(
    client: TestClient, project: str, focus_path: str
) -> list[dict[str, Any]]:
    response = client.post(
        "/v1/context/build",
        json={
            "project_id": project,
            "query": "zzzz unrelated words",
            "focus_paths": [focus_path],
            "channels": {"lexical": True, "semantic": False, "code": False},
            "budget_bytes": 16384,
        },
    )
    assert response.status_code == 200, response.text
    items = response.json()["package"]["items_by_section"].get("MEMORY", [])
    return list(items)


def _guide_item(body: dict[str, Any], qualified_name: str) -> dict[str, Any]:
    items: list[dict[str, Any]] = []
    if body["primary"] is not None:
        items.append(body["primary"])
    items.extend(body["secondary"])
    return next(item for item in items if item["qualified_name"] == qualified_name)


def test_agent_creates_pending_tier3_reuse_rule_proposal_without_creating_memory(
    client: TestClient, tmp_settings: Settings
) -> None:
    _indexed_project(client, tmp_settings)
    proposal_before = _count(tmp_settings, "memory_proposals")

    response = client.post("/v1/memory/proposals/reuse-rules", json=_rule_body())

    assert response.status_code == 201, response.text
    body = response.json()
    assert body["status"] == "PENDING"
    assert body["tier"] == 3
    assert body["origin"] == "agent"
    assert body["tenant_id"] == "default"
    assert body["project_id"] == "demo"
    assert body["summary"] == ("Reuse rule for avatars: pkg.avatars.load_avatar in pkg/avatars.py")
    assert body["base_versions"] == {}
    assert len(body["operations"]) == 1
    operation = body["operations"][0]
    conn = connect(tmp_settings.database_path, busy_timeout_ms=1000)
    try:
        sha = str(
            conn.execute(
                "SELECT sha256 FROM code_files WHERE project_id = 'demo' "
                "AND relative_path = 'pkg/avatars.py'"
            ).fetchone()[0]
        )
    finally:
        conn.close()
    assert operation == {
        "op": "create",
        "memory_type": "PROJECT_MEMORY",
        "content": (
            "Reuse pkg.avatars.load_avatar in pkg/avatars.py for avatars: "
            "reuse this loader for user avatars"
        ),
        "kind": "convention",
        "topic_key": None,
        "applies_to": None,
        "confidence": "MEDIUM",
        "actor": "agent-1",
        "session_id": "proposal",
        "harness": "proposal",
        "event_type": "observation",
        "source_type": "reuse_rule",
        "artifact_ref": "pkg/avatars.py",
        "evidence_type": "reuse_rule",
        "evidence_refs": ["pkg/avatars.py"],
        "excerpt": None,
        "timestamp": None,
        "anchor_path": "pkg/avatars.py",
        "anchor_qualified_name": "pkg.avatars.load_avatar",
        "anchor_file_sha256": sha,
    }
    assert _count(tmp_settings, "memory_proposals") == proposal_before + 1
    assert _count(tmp_settings, "memory_items") == 0
    assert _count(tmp_settings, "memory_anchors") == 0


def test_reuse_rule_origin_follows_human_or_agent_channel(tmp_path: Path) -> None:
    settings = Settings(
        database_path=tmp_path / "human.db",
        sqlite_busy_timeout_ms=1000,
        human_token=HUMAN,
        allowed_hosts=["127.0.0.1", "localhost", "[::1]", "testserver"],
    )
    app = create_app(settings)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        _indexed_project(client, settings)

        human = client.post(
            "/v1/memory/proposals/reuse-rules",
            json=_rule_body(actor="reviewer"),
            headers={"X-Mnemora-Human": HUMAN},
        )
        assert human.status_code == 201, human.text
        assert human.json()["origin"] == "human"
        assert human.json()["tier"] == 3
        assert human.json()["status"] == "PENDING"

        agent = client.post(
            "/v1/memory/proposals/reuse-rules",
            json=_rule_body(guidance="reuse this loader for avatar thumbnails"),
        )
        assert agent.status_code == 201, agent.text
        assert agent.json()["origin"] == "agent"

        before = _snapshot(settings)
        wrong = client.post(
            "/v1/memory/proposals/reuse-rules",
            json=_rule_body(),
            headers={"X-Mnemora-Human": "wrong-human-token-1234"},
        )
        assert wrong.status_code == 403
        assert wrong.json() == {"detail": "human action requires the human credential"}
        assert _snapshot(settings) == before


def test_reuse_rule_is_never_auto_applied_when_tier2_is_enabled(tmp_path: Path) -> None:
    settings = Settings(
        database_path=tmp_path / "tier2.db",
        sqlite_busy_timeout_ms=1000,
        human_token=HUMAN,
        allowed_hosts=["127.0.0.1", "localhost", "[::1]", "testserver"],
    )
    app = create_app(settings)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        _indexed_project(client, settings)
        configured = client.put(
            "/v1/memory/proposals/config",
            params={"project_id": "demo"},
            json={"enabled": True, "veto_window_seconds": 3600, "actor": "reviewer"},
            headers={"X-Mnemora-Human": HUMAN},
        )
        assert configured.status_code == 200, configured.text
        assert configured.json()["enabled"] is True

        created = client.post(
            "/v1/memory/proposals/reuse-rules",
            json=_rule_body(actor="reviewer"),
            headers={"X-Mnemora-Human": HUMAN},
        )
        assert created.status_code == 201, created.text
        body = created.json()
        assert body["tier"] == 3
        assert body["status"] == "PENDING"
        assert _count(settings, "memory_items") == 0
        assert _count(settings, "memory_anchors") == 0
        digest = client.get(
            "/v1/memory/proposals/digest",
            params={"project_id": "demo"},
        )
        assert digest.status_code == 200, digest.text
        assert digest.json()["entries"] == []


def test_rejected_secret_and_invalid_reuse_rules_leave_data_unchanged(
    client: TestClient, tmp_settings: Settings
) -> None:
    _indexed_project(client, tmp_settings)
    before = _snapshot(tmp_settings)

    invalid: list[dict[str, object]] = [
        {},
        _rule_body(domain_label="   "),
        _rule_body(domain_label="x" * 65),
        _rule_body(domain_label=f"leak {SECRET}"),
        _rule_body(entry_path="../escape.py"),
        _rule_body(entry_path="/abs/avatars.py"),
        _rule_body(entry_path="pkg//avatars.py"),
        _rule_body(entry_path=f"pkg/{SECRET}.py"),
        _rule_body(symbol="x" * 513),
        _rule_body(symbol=f"pkg.avatars.{SECRET}"),
        _rule_body(guidance="   "),
        _rule_body(guidance="x" * 501),
        _rule_body(guidance=f"use {SECRET}"),
        _rule_body(actor="   "),
        _rule_body(actor=f"leak {SECRET}"),
        _rule_body(entry_path="pkg/missing.py"),
        _rule_body(symbol="pkg.avatars.unknown"),
    ]
    for body in invalid:
        response = client.post("/v1/memory/proposals/reuse-rules", json=body)
        assert response.status_code == 422, (body, response.text)
        assert set(response.json()) == {"detail"}
        assert isinstance(response.json()["detail"], str)
    assert client.post(
        "/v1/memory/proposals/reuse-rules", json=_rule_body(entry_path="pkg/missing.py")
    ).json() == {"detail": "entry file is not indexed in this project"}
    assert client.post(
        "/v1/memory/proposals/reuse-rules", json=_rule_body(symbol="pkg.avatars.unknown")
    ).json() == {"detail": "symbol not found in the indexed entry file"}
    unknown = client.post(
        "/v1/memory/proposals/reuse-rules", json=_rule_body(project_id="missing-project")
    )
    assert unknown.status_code == 404
    assert unknown.json() == {"detail": "project not found"}
    assert _snapshot(tmp_settings) == before


def test_reuse_rule_route_enforces_tenant_isolation(
    client: TestClient, tmp_settings: Settings
) -> None:
    _indexed_project(client, tmp_settings)
    before = _snapshot(tmp_settings)

    for response in (
        client.post(
            "/v1/memory/proposals/reuse-rules",
            params={"tenant_id": "other"},
            json=_rule_body(),
        ),
        client.post(
            "/v1/memory/proposals/reuse-rules",
            json=_rule_body(tenant_id="other"),
        ),
    ):
        assert response.status_code == 403, response.text
        assert response.json() == {"detail": "tenant not allowed"}
    assert _snapshot(tmp_settings) == before

    created = client.post("/v1/memory/proposals/reuse-rules", json=_rule_body())
    assert created.status_code == 201, created.text
    proposal_id = str(created.json()["id"])
    assert (
        client.get(
            f"/v1/memory/proposals/{proposal_id}", params={"project_id": "other-project"}
        ).status_code
        == 404
    )
    assert (
        client.post(
            f"/v1/memory/proposals/{proposal_id}/apply",
            params={"project_id": "other-project"},
            json={"actor": "reviewer", "idempotency_key": "apply-other"},
        ).status_code
        == 404
    )
    assert _count(tmp_settings, "memory_items") == 0


def test_applied_reuse_rule_is_anchored_convention_and_marks_stale_after_edit(
    client: TestClient, tmp_settings: Settings
) -> None:
    root = _indexed_project(client, tmp_settings)
    created = client.post("/v1/memory/proposals/reuse-rules", json=_rule_body())
    assert created.status_code == 201, created.text
    proposal_id = str(created.json()["id"])
    memory_id = _apply_and_promote(client, proposal_id)

    conn = connect(tmp_settings.database_path, busy_timeout_ms=1000)
    try:
        item = conn.execute(
            "SELECT state, kind, source_trust FROM memory_items WHERE id = ?", (memory_id,)
        ).fetchone()
        assert item is not None
        assert str(item["state"]) == "ACTIVE"
        assert str(item["kind"]) == "convention"
        anchor = conn.execute(
            "SELECT tenant_id, project_id, relative_path, qualified_name, file_sha256 "
            "FROM memory_anchors WHERE memory_id = ?",
            (memory_id,),
        ).fetchone()
        assert anchor is not None
        assert tuple(anchor) == (
            "default",
            "demo",
            "pkg/avatars.py",
            "pkg.avatars.load_avatar",
            str(
                conn.execute(
                    "SELECT sha256 FROM code_files WHERE project_id = 'demo' "
                    "AND relative_path = 'pkg/avatars.py'"
                ).fetchone()[0]
            ),
        )
    finally:
        conn.close()

    items = _context_memory_texts(client, "demo", "pkg/avatars.py")
    rule = next(item for item in items if item["provenance"]["memory_id"] == memory_id)
    assert "Reuse pkg.avatars.load_avatar in pkg/avatars.py for avatars" in rule["text"]
    assert STALE_MARKER not in rule["text"]
    assert SYMBOL_MISSING not in rule["text"]

    avatars = root / "pkg" / "avatars.py"
    avatars.write_text(AVATARS_PY + "\n# edited\n", encoding="utf-8")
    synced = client.post("/v1/projects/demo/code/sync")
    assert synced.status_code == 200, synced.text

    assert _count(tmp_settings, "memory_items", "id = ? AND state = 'ACTIVE'", (memory_id,)) == 1
    assert _count(tmp_settings, "memory_anchors", "memory_id = ?", (memory_id,)) == 1
    edited_items = _context_memory_texts(client, "demo", "pkg/avatars.py")
    edited_rule = next(
        item for item in edited_items if item["provenance"]["memory_id"] == memory_id
    )
    assert f"({STALE_MARKER})" in edited_rule["text"]
    assert SYMBOL_MISSING not in edited_rule["text"]


def test_symbol_missing_after_removal_keeps_rule_active_and_flags_context_and_guide(
    client: TestClient, tmp_settings: Settings
) -> None:
    root = _indexed_project(client, tmp_settings)
    created = client.post("/v1/memory/proposals/reuse-rules", json=_rule_body())
    assert created.status_code == 201, created.text
    proposal_id = str(created.json()["id"])
    memory_id = _apply_and_promote(client, proposal_id)

    guide = client.post(
        "/v1/projects/demo/code/guide",
        json={"intent": "avatars", "max_bytes": 4000},
    )
    assert guide.status_code == 200, guide.text
    module_item = _guide_item(guide.json(), "pkg.avatars")
    assert [
        (rule["memory_id"], rule["stale"], rule["symbol_missing"])
        for rule in module_item["reuse_rules"]
    ] == [(memory_id, False, False)]

    other_app = root / "pkg" / "avatar_utils.py"
    other_app.write_text("def unused_placeholder() -> int:\n    return 1\n", encoding="utf-8")
    avatars = root / "pkg" / "avatars.py"
    avatars.write_text(other_app.read_text(encoding="utf-8"), encoding="utf-8")
    synced = client.post("/v1/projects/demo/code/sync")
    assert synced.status_code == 200, synced.text

    assert _count(tmp_settings, "memory_items", "id = ? AND state = 'ACTIVE'", (memory_id,)) == 1
    assert _count(tmp_settings, "memory_anchors", "memory_id = ?", (memory_id,)) == 1

    items = _context_memory_texts(client, "demo", "pkg/avatars.py")
    rule = next(item for item in items if item["provenance"]["memory_id"] == memory_id)
    assert f"({STALE_MARKER})" in rule["text"]
    assert f"({SYMBOL_MISSING})" in rule["text"]

    missing_guide = client.post(
        "/v1/projects/demo/code/guide",
        json={"intent": "avatars", "max_bytes": 4000},
    )
    assert missing_guide.status_code == 200, missing_guide.text
    missing_module = _guide_item(missing_guide.json(), "pkg.avatars")
    assert [
        (rule["memory_id"], rule["stale"], rule["symbol_missing"])
        for rule in missing_module["reuse_rules"]
    ] == [(memory_id, True, True)]
    assert f"({SYMBOL_MISSING})" in missing_guide.json()["text"]
    assert f"({STALE_MARKER})" in missing_guide.json()["text"]


def test_duplicate_helper_hint_exact_output_in_impact_and_guide(
    client: TestClient, tmp_settings: Settings
) -> None:
    _indexed_project(client, tmp_settings)
    expected_hint = {
        "label": "weak",
        "name": "load_avatar",
        "qualified_name": "pkg.legacy.avatars.load_avatar",
        "file_path": "pkg/legacy/avatars.py",
        "start_line": 1,
        "end_line": 2,
    }

    impact = client.get(
        "/v1/projects/demo/code/impact",
        params={"qualified_name": "pkg.avatars.load_avatar", "max_depth": 1},
    )
    assert impact.status_code == 200, impact.text
    assert impact.json()["duplicate_helpers"] == [expected_hint]
    assert impact.json()["duplicate_helpers"] == [
        {
            "label": "weak",
            "name": "load_avatar",
            "qualified_name": "pkg.legacy.avatars.load_avatar",
            "file_path": "pkg/legacy/avatars.py",
            "start_line": 1,
            "end_line": 2,
        }
    ]

    unique = client.get(
        "/v1/projects/demo/code/impact",
        params={"qualified_name": "pkg.other.load_avatar", "max_depth": 1},
    )
    assert unique.status_code == 200, unique.text
    assert "duplicate_helpers" not in unique.json()
    assert "duplicate_helpers" not in unique.text

    guide = client.post(
        "/v1/projects/demo/code/guide",
        json={"intent": "load_avatar", "max_bytes": 4000},
    )
    assert guide.status_code == 200, guide.text
    body = guide.json()
    avatars_item = _guide_item(body, "pkg.avatars.load_avatar")
    assert avatars_item["duplicate_helpers"] == [expected_hint]
    assert (
        "duplicate (weak): pkg.legacy.avatars.load_avatar pkg/legacy/avatars.py:1-2" in body["text"]
    )
    legacy_item = _guide_item(body, "pkg.legacy.avatars.load_avatar")
    assert legacy_item["duplicate_helpers"] == [
        {
            "label": "weak",
            "name": "load_avatar",
            "qualified_name": "pkg.avatars.load_avatar",
            "file_path": "pkg/avatars.py",
            "start_line": 1,
            "end_line": 2,
        }
    ]
    other_item = _guide_item(body, "pkg.other.load_avatar")
    assert "duplicate_helpers" not in other_item


def test_guide_render_exact_reuse_rule_markers_and_interval(
    client: TestClient, tmp_settings: Settings
) -> None:
    root = _indexed_project(client, tmp_settings)
    created = client.post("/v1/memory/proposals/reuse-rules", json=_rule_body())
    assert created.status_code == 201, created.text
    proposal_id = str(created.json()["id"])
    memory_id = _apply_and_promote(client, proposal_id)

    guide = client.post(
        "/v1/projects/demo/code/guide",
        json={"intent": "load_avatar", "max_bytes": 4000},
    )
    assert guide.status_code == 200, guide.text
    body = guide.json()
    avatars_item = _guide_item(body, "pkg.avatars.load_avatar")
    assert avatars_item["reuse_rules"] == [
        {
            "memory_id": memory_id,
            "text": (
                "Reuse pkg.avatars.load_avatar in pkg/avatars.py for avatars: "
                "reuse this loader for user avatars"
            ),
            "relative_path": "pkg/avatars.py",
            "qualified_name": "pkg.avatars.load_avatar",
            "stale": False,
            "symbol_missing": False,
        }
    ]
    assert (
        "reuse-rule: Reuse pkg.avatars.load_avatar in pkg/avatars.py for avatars: "
        "reuse this loader for user avatars"
    ) in body["text"]

    avatars = root / "pkg" / "avatars.py"
    avatars.write_text(AVATARS_PY + "\n# edited\n", encoding="utf-8")
    synced = client.post("/v1/projects/demo/code/sync")
    assert synced.status_code == 200, synced.text
    stale_guide = client.post(
        "/v1/projects/demo/code/guide",
        json={"intent": "load_avatar", "max_bytes": 4000},
    )
    assert stale_guide.status_code == 200, stale_guide.text
    stale_item = _guide_item(stale_guide.json(), "pkg.avatars.load_avatar")
    assert stale_item["reuse_rules"][0]["stale"] is True
    assert stale_item["reuse_rules"][0]["symbol_missing"] is False
    assert f"({STALE_MARKER})" in stale_guide.json()["text"]
