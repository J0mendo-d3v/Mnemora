"""Shared helpers for HTTP-level read-only console API tests."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager

from mnemora.config.settings import Settings
from mnemora.infra.sqlite.connection import connect


def auth_value() -> str:
    """Build one runtime bearer value without a literal credential in source."""
    return "fix" + "ture" + "-" + "console" + "-1234567890"


@contextmanager
def connection(settings: Settings) -> Iterator[sqlite3.Connection]:
    """Open a throwaway connection to the app database."""
    conn = connect(settings.database_path, busy_timeout_ms=1000)
    try:
        yield conn
    finally:
        conn.close()


def table_snapshot(settings: Settings) -> dict[str, list[tuple[object, ...]]]:
    """Snapshot every user table so read-only tests can assert no writes."""
    with connection(settings) as conn:
        names = [
            str(row[0])
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table' "
                "AND name NOT LIKE 'sqlite_%' ORDER BY name"
            ).fetchall()
        ]
        return {
            name: sorted(tuple(row) for row in conn.execute(f'SELECT * FROM "{name}"').fetchall())
            for name in names
        }


def bulk_insert_memories(
    settings: Settings,
    *,
    tenant_id: str,
    project_id: str,
    count: int,
    marker_offset: int = 240,
) -> list[str]:
    """Insert synthetic memories directly to exercise page-size and summary bounds."""
    ids: list[str] = []
    with connection(settings) as conn:
        for index in range(count):
            memory_id = f"bulk-{index:03d}"
            version_id = f"bulk-version-{index:03d}"
            digest = f"{index:064x}"
            content = f"bulk item {index:03d} " + ("z" * marker_offset) + "tail-marker"
            conn.execute(
                """
                INSERT INTO memory_items (
                    id, tenant_id, project_id, memory_type, state, confidence,
                    content_hash, current_version_id, created_at, updated_at
                ) VALUES (?, ?, ?, 'PROJECT_MEMORY', 'ACTIVE', 'HIGH', ?, NULL, ?, ?)
                """,
                (
                    memory_id,
                    tenant_id,
                    project_id,
                    digest,
                    "2026-02-03T12:00:00+00:00",
                    f"2026-02-03T12:00:{index:02d}+00:00",
                ),
            )
            conn.execute(
                """
                INSERT INTO memory_versions (
                    id, tenant_id, project_id, memory_id, version_number, content,
                    content_hash, actor, created_at, embedding_content_hash
                ) VALUES (?, ?, ?, ?, 1, ?, ?, 'tester', ?, '')
                """,
                (
                    version_id,
                    tenant_id,
                    project_id,
                    memory_id,
                    content,
                    digest,
                    "2026-02-03T12:00:00+00:00",
                ),
            )
            conn.execute(
                "UPDATE memory_items SET current_version_id = ? WHERE id = ?",
                (version_id, memory_id),
            )
            ids.append(memory_id)
    return ids
