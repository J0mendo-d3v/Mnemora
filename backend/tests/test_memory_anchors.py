"""Acceptance tests for code-linked memory anchors and context ranking (T15, S9)."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

import pytest
from pydantic import ValidationError

from code_index_support import FixedClock, build_services, open_database, register_project
from code_persistence_support import save_file, save_project, save_symbol
from context_engine_support import TENANT, add_memory, settings_for
from mnemora.code_intel.kinds import Language
from mnemora.context_engine import ContextItemKind, ContextRequest
from mnemora.curator.service import CuratorService
from mnemora.infra.sqlite import context_channels
from mnemora.infra.sqlite.connection import connect
from mnemora.infra.sqlite.context_channels import build_context_engine
from mnemora.infra.sqlite.memory_uow import SqliteMemoryUnitOfWork
from mnemora.infra.sqlite.migrations import apply_migrations
from mnemora.memory.entities import MemoryAnchor
from mnemora.memory.enums import MemoryState
from mnemora.memory.errors import MemoryNotFoundError, MemoryValidationError

NOW = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
SHA_A = "a" * 64
SHA_B = "b" * 64
STALE_MARKER = "revisar: el código cambió"


@pytest.fixture
def connection(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    conn = connect(tmp_path / "anchors.db", busy_timeout_ms=1000)
    apply_migrations(conn)
    try:
        yield conn
    finally:
        conn.close()


def _memory(connection: sqlite3.Connection, content: str = "fact") -> str:
    return add_memory(connection, content, state=MemoryState.ACTIVE)


def _curator(connection: sqlite3.Connection) -> CuratorService:
    return CuratorService(SqliteMemoryUnitOfWork(connection))


def _anchor(
    curator: CuratorService,
    memory_id: str,
    *,
    path: str = "pkg/app.py",
    qualified_name: str = "",
    sha: str = SHA_A,
    tenant_id: str | None = None,
    project_id: str | None = None,
) -> MemoryAnchor:
    return curator.add_anchor(
        memory_id,
        relative_path=path,
        qualified_name=qualified_name,
        file_sha256=sha,
        tenant_id=tenant_id,
        project_id=project_id,
    )


def test_anchor_model_validates_sha256_and_relative_path() -> None:
    with pytest.raises(ValidationError):
        MemoryAnchor(
            memory_id="memory-1",
            project_id="proj-1",
            relative_path="pkg/app.py",
            file_sha256="short",
            created_at=NOW,
        )


def test_add_anchor_is_idempotent_scoped_and_rejects_invalid_input(
    connection: sqlite3.Connection,
) -> None:
    curator = _curator(connection)
    memory_id = _memory(connection, "anchored fact")
    before = connection.execute("SELECT COUNT(*) FROM memory_anchors").fetchone()[0]

    first = _anchor(curator, memory_id, qualified_name="pkg.app.run")
    second = _anchor(curator, memory_id, qualified_name="pkg.app.run", sha=SHA_B)

    assert first.memory_id == memory_id
    assert second.file_sha256 == SHA_B
    rows = connection.execute("SELECT * FROM memory_anchors").fetchall()
    assert len(rows) == 1
    assert str(rows[0]["file_sha256"]) == SHA_B
    anchors = curator.list_anchors(memory_id, tenant_id="default", project_id="proj-1")
    assert [(item.relative_path, item.qualified_name) for item in anchors] == [
        ("pkg/app.py", "pkg.app.run")
    ]

    for path, sha in (("../escape.py", SHA_A), ("/abs/app.py", SHA_A), ("pkg/app.py", "z" * 63)):
        with pytest.raises((MemoryValidationError, ValidationError)):
            curator.add_anchor(
                memory_id,
                relative_path=path,
                qualified_name="",
                file_sha256=sha,
                tenant_id="default",
                project_id="proj-1",
            )
    with pytest.raises(MemoryNotFoundError):
        curator.add_anchor(
            memory_id,
            relative_path="pkg/app.py",
            qualified_name="",
            file_sha256=SHA_A,
            tenant_id="other",
            project_id="proj-1",
        )
    with pytest.raises(MemoryNotFoundError):
        curator.add_anchor(
            memory_id,
            relative_path="pkg/app.py",
            qualified_name="",
            file_sha256=SHA_A,
            tenant_id="default",
            project_id="proj-2",
        )
    with pytest.raises(MemoryNotFoundError):
        curator.list_anchors(memory_id, tenant_id="other", project_id="proj-1")
    assert connection.execute("SELECT COUNT(*) FROM memory_anchors").fetchone()[0] == len(rows)
    assert before == 0


def test_delete_and_delete_by_origin_purge_anchors(
    connection: sqlite3.Connection,
) -> None:
    curator = _curator(connection)
    origin_memory = _memory(connection, "origin fact")
    _anchor(curator, origin_memory, path="pkg/origin.py")

    result = curator.delete_by_origin(
        "session-1",
        actor="reviewer",
        reason="remove origin",
        idempotency_key="origin-1",
        tenant_id="default",
        project_id="proj-1",
    )
    assert origin_memory in result.deleted_memory_ids
    remaining = connection.execute(
        "SELECT COUNT(*) FROM memory_anchors WHERE memory_id = ?", (origin_memory,)
    ).fetchone()[0]
    assert remaining == 0

    kept = _memory(connection, "delete me")
    _anchor(curator, kept, path="pkg/delete.py")
    approval = curator.record_delete_approval(kept, actor="reviewer", reason="cleanup")
    curator.delete(kept, approval_id=approval.id)
    assert (
        connection.execute(
            "SELECT COUNT(*) FROM memory_anchors WHERE memory_id = ?", (kept,)
        ).fetchone()[0]
        == 0
    )


def test_anchor_candidates_apply_each_filter_clause_with_focus_paths_and_symbols(
    connection: sqlite3.Connection,
) -> None:
    curator = _curator(connection)
    first = _memory(connection, "la base usa wal interno")
    second = _memory(connection, "el timeout es de dos segundos")
    save_project(connection)
    save_file(connection, "pkg/a.py", sha256=SHA_A)
    save_symbol(connection, relative_path="pkg/a.py", name="call", qualified_name="pkg.a.call")
    for memory_id, name in ((first, "pkg.a.alpha"), (second, "pkg.a.beta")):
        _anchor(curator, memory_id, path="pkg/a.py", qualified_name=name, sha=SHA_A)

    def search(**fields: object) -> tuple[str, ...]:
        channel = context_channels.SqliteLexicalMemoryChannel(connection, clock=FixedClock())
        request = ContextRequest(tenant_id=TENANT, project_id="proj-1", query="zzzz", **fields)
        return tuple(item.memory_id for item in channel.search(request, limit=10))

    before, after = datetime(2000, 1, 1, tzinfo=UTC), datetime(2100, 1, 1, tzinfo=UTC)
    matching = (
        {},
        {"source_kinds": ("session",)},
        {"date_from": before},
        {"date_to": after},
        {"source_kinds": ("session",), "date_from": before, "date_to": after},
    )
    excluding = (
        {"source_kinds": ("review",)},
        {"date_from": after},
        {"date_to": before},
    )
    for focus in ({"focus_paths": ("pkg/a.py",)}, {"focus_symbols": ("pkg.a.call",)}):
        results = [search(**focus, **filters) for filters in (*matching, *excluding)]
        assert results == [(first, second)] * len(matching) + [()] * len(excluding)


def test_context_ranks_focus_anchors_then_one_hop_and_marks_hash_change_stale(
    tmp_path: Path,
) -> None:
    root = tmp_path / "project"
    (root / "pkg").mkdir(parents=True)
    (root / "pkg" / "__init__.py").write_text("", encoding="utf-8")
    (root / "pkg" / "a.py").write_text(
        "# WHY: keep the lockfile pinned\n"
        "from pkg.b import target\n\n"
        "def call() -> int:\n    return target()\n",
        encoding="utf-8",
    )
    (root / "pkg" / "b.py").write_text("def target() -> int:\n    return 1\n", encoding="utf-8")
    db_path = tmp_path / "context.db"
    connection = open_database(db_path)
    try:
        project = register_project(root, project_id="proj-1", languages=(Language.PYTHON,))
        clock = FixedClock()
        indexer, _ = build_services(connection, clock=clock)
        indexer.index(project)
        file_hashes = {
            str(row["relative_path"]): str(row["sha256"])
            for row in connection.execute("SELECT relative_path, sha256 FROM code_files").fetchall()
        }
        direct = _memory(connection, "La base usa WAL interno")
        neighbor = _memory(connection, "El timeout es de dos segundos")
        unanchored = _memory(connection, "Texto sin relación con archivos")
        curator = _curator(connection)
        _anchor(
            curator,
            direct,
            path="pkg/a.py",
            qualified_name="pkg.a.call",
            sha=file_hashes["pkg/a.py"],
        )
        _anchor(
            curator,
            neighbor,
            path="pkg/b.py",
            qualified_name="pkg.b.target",
            sha=file_hashes["pkg/b.py"],
        )
        other_tenant = add_memory(
            connection,
            "otro tenant no visible",
            tenant_id="other",
            project_id="proj-1",
        )
        _anchor(
            curator,
            other_tenant,
            path="pkg/a.py",
            sha=file_hashes["pkg/a.py"],
            tenant_id="other",
        )
        service = build_context_engine(connection, settings_for(db_path))
        request = ContextRequest(
            tenant_id=TENANT,
            project_id="proj-1",
            query="descarga de imagenes externas",
            focus_paths=("pkg/a.py",),
            channels={"lexical": True, "semantic": False, "code": False},
            budget_bytes=16384,
        )

        result = service.build(request)
        memories = result.items_by_section.get(ContextItemKind.MEMORY, ())
        memory_ids = [item.provenance.memory_id for item in memories]
        assert direct in memory_ids
        assert neighbor in memory_ids
        assert other_tenant not in memory_ids
        assert memory_ids.index(direct) < memory_ids.index(neighbor)
        direct_item = next(item for item in memories if item.provenance.memory_id == direct)
        assert STALE_MARKER not in direct_item.text
        assert "La base usa WAL interno" in direct_item.text

        # Editing the anchored file changes its hash: the memory stays ACTIVE,
        # is still surfaced by focus and is marked for review.
        a_path = root / "pkg" / "a.py"
        a_path.write_text(a_path.read_text(encoding="utf-8") + "\n# edited\n", encoding="utf-8")
        indexer.sync(project)
        assert (
            connection.execute("SELECT state FROM memory_items WHERE id = ?", (direct,)).fetchone()[
                0
            ]
            == "ACTIVE"
        )
        assert (
            connection.execute(
                "SELECT COUNT(*) FROM memory_anchors WHERE memory_id = ?", (direct,)
            ).fetchone()[0]
            == 1
        )
        edited = service.build(request)
        edited_memories = edited.items_by_section.get(ContextItemKind.MEMORY, ())
        direct_item = next(item for item in edited_memories if item.provenance.memory_id == direct)
        assert STALE_MARKER in direct_item.text
        assert "La base usa WAL interno" in direct_item.text
        assert direct in [item.provenance.memory_id for item in edited_memories]
        assert unanchored not in {direct, neighbor}
    finally:
        connection.close()
