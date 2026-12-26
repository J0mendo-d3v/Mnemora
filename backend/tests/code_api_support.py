"""Shared helpers for HTTP-level code-intelligence tests (S10, S11, S13)."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from code_corpus_support import expected_manifest, materialize_project
from mnemora.config.settings import Settings
from mnemora.infra.sqlite.connection import connect

CODE_TABLES = (
    "code_projects",
    "code_files",
    "code_symbols",
    "code_edges",
    "code_unresolved_refs",
    "code_unresolved_candidates",
    "code_index_runs",
    "code_symbol_fts",
    "code_symbol_segment_fts",
)


def project_payload(
    root: Path | str,
    *,
    languages: list[str] | None = None,
    extra_ignores: list[str] | None = None,
) -> dict[str, Any]:
    body: dict[str, Any] = {"root": str(root)}
    if languages is not None:
        body["languages"] = languages
    if extra_ignores is not None:
        body["extra_ignores"] = extra_ignores
    return body


def materialize(project: str, base: Path, *, name: str | None = None) -> Path:
    destination = base / (name or f"fixture-{project}")
    destination.mkdir(parents=True, exist_ok=True)
    return materialize_project(project, destination)


def register_and_index(
    client: TestClient,
    *,
    project_id: str,
    root: Path,
    languages: list[str],
    tenant_id: str = "default",
    extra_ignores: list[str] | None = None,
) -> dict[str, Any]:
    registered = client.put(
        f"/v1/projects/{project_id}/code",
        params={"tenant_id": tenant_id},
        json=project_payload(root, languages=languages, extra_ignores=extra_ignores),
    )
    assert registered.status_code == 200, registered.text
    indexed = client.post(
        f"/v1/projects/{project_id}/code/index",
        params={"tenant_id": tenant_id},
    )
    assert indexed.status_code == 200, indexed.text
    return dict(indexed.json())


def setup_corpus(
    client: TestClient,
    settings: Settings,
    project: str,
    *,
    project_id: str | None = None,
    tenant_id: str = "default",
) -> tuple[Path, dict[str, Any]]:
    manifest = expected_manifest(project)
    root = materialize(
        project, settings.database_path.parent, name=f"src-{project_id or project}-{tenant_id}"
    )
    register_and_index(
        client,
        project_id=project_id or project,
        root=root,
        languages=list(manifest["languages"]),
        tenant_id=tenant_id,
    )
    return root, manifest


@contextmanager
def connection(settings: Settings) -> Iterator[sqlite3.Connection]:
    conn = connect(settings.database_path, busy_timeout_ms=1000)
    try:
        yield conn
    finally:
        conn.close()


def table_snapshot(
    settings: Settings, tables: tuple[str, ...] = CODE_TABLES
) -> dict[str, list[tuple[object, ...]]]:
    with connection(settings) as conn:
        return {
            table: sorted(tuple(row) for row in conn.execute(f"SELECT * FROM {table}").fetchall())
            for table in tables
        }


def scalar(settings: Settings, statement: str, params: tuple[object, ...] = ()) -> int:
    with connection(settings) as conn:
        row = conn.execute(statement, params).fetchone()
        assert row is not None
        return int(row[0])


def edge_tuples(relations: list[dict[str, Any]]) -> list[tuple[str, str, str, str]]:
    return sorted(
        (
            str(item["edge_kind"]),
            str(item["source_qualified_name"]),
            str(item["target_qualified_name"]),
            str(item["confidence"]),
        )
        for item in relations
    )


def manifest_edge_tuples(
    manifest: dict[str, Any],
    kinds: set[str] | None = None,
    *,
    source: str | None = None,
    target: str | None = None,
) -> list[tuple[str, str, str, str]]:
    return sorted(
        (
            str(item["kind"]),
            str(item["source"]),
            str(item["target"]),
            str(item["confidence"]),
        )
        for item in manifest["resolved_edges"]
        if (kinds is None or item["kind"] in kinds)
        and (source is None or item["source"] == source)
        and (target is None or item["target"] == target)
    )


def symbol_id_for(client: TestClient, project_id: str, qualified_name: str) -> str:
    response = client.get(
        f"/v1/projects/{project_id}/code/symbol",
        params={"qualified_name": qualified_name},
    )
    assert response.status_code == 200, response.text
    return str(response.json()["symbol"]["id"])


def seed_running_run(
    settings: Settings,
    *,
    tenant_id: str,
    project_id: str,
    run_id: str = "busy-run",
    kind: str = "sync",
) -> None:
    started_at = datetime.now(UTC).isoformat()
    with connection(settings) as conn:
        conn.execute(
            """
            INSERT INTO code_index_runs (
                id, tenant_id, project_id, kind, status, started_at
            ) VALUES (?, ?, ?, ?, 'RUNNING', ?)
            """,
            (run_id, tenant_id, project_id, kind, started_at),
        )


def write_clean_project(root: Path) -> None:
    """Create a small clean Python project (no parse errors or secret files)."""
    (root / "pkg").mkdir(parents=True, exist_ok=True)
    (root / "pkg" / "__init__.py").write_text("", encoding="utf-8")
    (root / "pkg" / "models.py").write_text(
        "class User:\n"
        "    def __init__(self, name: str) -> None:\n"
        "        self.name = name\n"
        "\n"
        "    def greet(self) -> str:\n"
        '        return f"hello {self.name}"\n',
        encoding="utf-8",
    )
    (root / "pkg" / "services.py").write_text(
        "from pkg.models import User\n"
        "\n"
        "def build_user(name: str) -> User:\n"
        "    return User(name)\n"
        "\n"
        "def announce(name: str) -> str:\n"
        "    user = build_user(name)\n"
        "    return user.greet()\n",
        encoding="utf-8",
    )
    (root / "pkg" / "main.py").write_text(
        'from pkg.services import announce\n\ndef main() -> str:\n    return announce("world")\n',
        encoding="utf-8",
    )
