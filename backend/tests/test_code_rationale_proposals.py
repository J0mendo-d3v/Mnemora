"""Acceptance tests for rationale code comments becoming proposals (T15, S9, S16)."""

from __future__ import annotations

import json
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from code_api_support import connection, project_payload
from mnemora.api import create_app
from mnemora.config.settings import Settings
from mnemora.config.tiering import Tier2AutoApplyConfig
from mnemora.curator.service import CuratorService
from mnemora.infra.codeintel.python_extractor import PythonExtractor
from mnemora.infra.codeintel.typescript_extractor import TypeScriptExtractor
from mnemora.infra.sqlite.connection import connect
from mnemora.infra.sqlite.memory_uow import SqliteMemoryUnitOfWork
from mnemora.infra.sqlite.migrations import apply_migrations
from mnemora.proposals.enums import ProposalOrigin, ProposalStatus, ProposalTier
from mnemora.proposals.models import CreateOperation

SECRET = "sk-abcdefghijklmnopqrstuvwx"


@pytest.fixture
def client(tmp_settings: Settings) -> Iterator[TestClient]:
    app = create_app(tmp_settings)
    with TestClient(app, base_url="http://127.0.0.1") as test_client:
        yield test_client


def _write_project(root: Path, *, why: str = "keep the lockfile pinned") -> Path:
    (root / "pkg").mkdir(parents=True, exist_ok=True)
    (root / "pkg" / "__init__.py").write_text("", encoding="utf-8")
    source = (
        f"# WHY: {why}\n"
        "# DECISION: use sqlite for local state\n"
        "# ordinary comment ignored\n"
        f"# NOTE: token {SECRET}\n"
        "\n"
        "def run(value: int) -> int:\n"
        "    # NOTE: keep timeouts bounded\n"
        "    return value + 1\n"
    )
    (root / "pkg" / "app.py").write_text(source, encoding="utf-8")
    return root


def _register_and_index(client: TestClient, root: Path, *, project: str = "demo") -> None:
    registered = client.put(
        f"/v1/projects/{project}/code",
        json=project_payload(root, languages=["python"]),
    )
    assert registered.status_code == 200, registered.text
    indexed = client.post(f"/v1/projects/{project}/code/index")
    assert indexed.status_code == 200, indexed.text


def _sync(client: TestClient, *, project: str = "demo") -> None:
    synced = client.post(f"/v1/projects/{project}/code/sync")
    assert synced.status_code == 200, synced.text


def _proposals(client: TestClient, *, project: str = "demo") -> list[dict[str, object]]:
    response = client.get("/v1/memory/proposals", params={"project_id": project})
    assert response.status_code == 200, response.text
    return list(response.json()["proposals"])


def _rationale(client: TestClient, *, project: str = "demo") -> list[dict[str, object]]:
    return [
        proposal
        for proposal in _proposals(client, project=project)
        if proposal["origin"] == "rationale"
    ]


def test_extractors_expose_only_marked_rationale_comments_with_enclosing_symbol() -> None:
    python_source = (
        b"# WHY: choose sqlite\n# plain note\ndef run():\n    # NOTE: bounded work\n    return 1\n"
    )
    python_result = PythonExtractor().extract(python_source, "pkg/app.py")
    assert [(c.marker, c.text, c.qualified_name) for c in python_result.comments] == [
        ("WHY", "WHY: choose sqlite", "pkg.app"),
        ("NOTE", "NOTE: bounded work", "pkg.app.run"),
    ]

    typescript_source = (
        b"// DECISION: keep modules small\n"
        b"export function run() {\n"
        b"  /* NOTE: first line\n"
        b"     second line */\n"
        b"  return 1;\n"
        b"}\n"
    )
    typescript_result = TypeScriptExtractor().extract(typescript_source, "src/app.ts")
    assert [(c.marker, c.text, c.qualified_name) for c in typescript_result.comments] == [
        ("DECISION", "DECISION: keep modules small", "src/app"),
        ("NOTE", "NOTE: first line second line", "src/app.run"),
    ]


def test_index_turns_marked_comments_into_tier3_rationale_proposals_once(
    client: TestClient, tmp_settings: Settings
) -> None:
    root = _write_project(tmp_settings.database_path.parent / "demo")
    _register_and_index(client, root)

    rationale = _rationale(client, project="demo")
    assert len(rationale) == 3
    assert all(item["status"] == "PENDING" for item in rationale)
    assert all(item["tier"] == 3 for item in rationale)
    assert all(item["operations"][0]["op"] == "create" for item in rationale)
    contents = sorted(str(item["operations"][0]["content"]) for item in rationale)
    assert contents == [
        "DECISION: use sqlite for local state",
        "NOTE: keep timeouts bounded",
        "WHY: keep the lockfile pinned",
    ]
    by_content = {
        str(item["operations"][0]["content"]): item["operations"][0] for item in rationale
    }
    assert by_content["WHY: keep the lockfile pinned"]["anchor_qualified_name"] == "pkg.app"
    assert by_content["NOTE: keep timeouts bounded"]["anchor_qualified_name"] == "pkg.app.run"
    assert all(
        op["anchor_path"] == "pkg/app.py" and len(op["anchor_file_sha256"]) == 64
        for op in by_content.values()
    )
    with connection(tmp_settings) as conn:
        assert int(conn.execute("SELECT COUNT(*) FROM memory_items").fetchone()[0]) == 0
        serialized = json.dumps(
            [tuple(row) for row in conn.execute("SELECT * FROM memory_proposals").fetchall()]
        )
    assert SECRET not in serialized

    first_ids = sorted(str(item["id"]) for item in rationale)
    _register_and_index(client, root)
    assert sorted(str(item["id"]) for item in _rationale(client, project="demo")) == first_ids

    app_path = root / "pkg" / "app.py"
    text = app_path.read_text(encoding="utf-8")
    text = text.replace("keep the lockfile pinned", "keep the lockfile pinned weekly")
    text = text.replace("# DECISION: use sqlite for local state\n", "")
    app_path.write_text(text, encoding="utf-8")
    _sync(client, project="demo")
    after_change = _rationale(client, project="demo")
    assert len(after_change) == 4
    assert any(
        item["operations"][0]["content"] == "WHY: keep the lockfile pinned weekly"
        for item in after_change
    )
    assert not any(
        item["operations"][0]["content"] == "DECISION: use sqlite for local state"
        for item in after_change
        if item["id"] not in first_ids
    )


def test_applying_a_rationale_proposal_creates_untrusted_memory_and_anchor(
    client: TestClient, tmp_settings: Settings
) -> None:
    root = _write_project(tmp_settings.database_path.parent / "demo")
    _register_and_index(client, root)
    proposal = next(
        item
        for item in _rationale(client, project="demo")
        if item["operations"][0]["content"] == "WHY: keep the lockfile pinned"
    )
    applied = client.post(
        f"/v1/memory/proposals/{proposal['id']}/apply",
        params={"project_id": "demo"},
        json={"actor": "reviewer", "idempotency_key": "apply-rationale"},
    )
    assert applied.status_code == 200, applied.text
    memory_id = str(applied.json()["changed_memory_ids"][0])

    with connection(tmp_settings) as conn:
        item = conn.execute(
            "SELECT state, source_trust FROM memory_items WHERE id = ?", (memory_id,)
        ).fetchone()
        assert item is not None
        assert str(item["state"]) == "CANDIDATE"
        assert str(item["source_trust"]) == "UNTRUSTED"
        evidence = conn.execute(
            "SELECT source_trust, reference FROM memory_evidence WHERE memory_id = ?",
            (memory_id,),
        ).fetchall()
        assert [(str(row["source_trust"]), str(row["reference"])) for row in evidence] == [
            ("UNTRUSTED", "pkg/app.py")
        ]
        anchor = conn.execute(
            "SELECT tenant_id, project_id, relative_path, qualified_name, file_sha256 "
            "FROM memory_anchors WHERE memory_id = ?",
            (memory_id,),
        ).fetchone()
        assert anchor is not None
        assert tuple(anchor) == (
            "default",
            "demo",
            "pkg/app.py",
            "pkg.app",
            str(
                conn.execute(
                    "SELECT sha256 FROM code_files WHERE relative_path = 'pkg/app.py'"
                ).fetchone()[0]
            ),
        )
        symbols = conn.execute("SELECT COUNT(*) FROM code_symbols").fetchone()[0]
    assert symbols > 0
    # Re-indexing replaces symbols and files without touching the anchor.
    _register_and_index(client, root)
    with connection(tmp_settings) as conn:
        assert int(conn.execute("SELECT COUNT(*) FROM memory_anchors").fetchone()[0]) == 1


def test_rationale_proposals_fail_closed_to_tier3_even_with_tier2_enabled(
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "rationale.db"
    connection = connect(db_path, busy_timeout_ms=1000)
    apply_migrations(connection)
    try:
        curator = CuratorService(
            SqliteMemoryUnitOfWork(connection),
            tier2_config=Tier2AutoApplyConfig(enabled_projects=("proj-1",)),
            clock=lambda: datetime(2026, 12, 1, tzinfo=UTC),
        )
        operation = CreateOperation(
            op="create",
            content="WHY: keep the lockfile pinned",
            artifact_ref="pkg/app.py",
            evidence_refs=("pkg/app.py",),
            evidence_type="code_comment",
            anchor_path="pkg/app.py",
            anchor_qualified_name="pkg.app",
            anchor_file_sha256="a" * 64,
        )
        proposal = curator.create_proposal(
            tenant_id="default",
            project_id="proj-1",
            origin=ProposalOrigin.RATIONALE,
            summary="Rationale comment (WHY) in pkg/app.py",
            actor="system:rationale",
            operations=(operation,),
        )
        assert proposal.tier is ProposalTier.TIER_3
        assert proposal.status is ProposalStatus.PENDING
        assert int(connection.execute("SELECT COUNT(*) FROM memory_items").fetchone()[0]) == 0
        assert int(connection.execute("SELECT COUNT(*) FROM memory_anchors").fetchone()[0]) == 0
    finally:
        connection.close()
