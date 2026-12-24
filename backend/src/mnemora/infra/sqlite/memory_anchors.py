"""SQLite persistence for code-linked memory anchors (S9, S12)."""

from __future__ import annotations

import sqlite3
from typing import ClassVar

from mnemora.infra.sqlite.memory_authorization import MemoryWriteRepository
from mnemora.memory.entities import MemoryAnchor
from mnemora.memory.errors import MemoryNotFoundError
from mnemora.memory.validity import canonical_utc_text, parse_utc_text

_COLUMNS = (
    "memory_id, tenant_id, project_id, relative_path, qualified_name, file_sha256, created_at"
)


def _anchor_from_row(row: sqlite3.Row) -> MemoryAnchor:
    return MemoryAnchor(
        memory_id=str(row["memory_id"]),
        tenant_id=str(row["tenant_id"]),
        project_id=str(row["project_id"]),
        relative_path=str(row["relative_path"]),
        qualified_name=str(row["qualified_name"]),
        file_sha256=str(row["file_sha256"]),
        created_at=parse_utc_text(str(row["created_at"])),
    )


class SqliteMemoryAnchorRepository(MemoryWriteRepository):
    """SQLite persistence for `memory_anchors` rows."""

    tables: ClassVar[tuple[str, ...]] = ("memory_anchors",)

    def _require_memory(self, memory_id: str) -> None:
        row = self.connection.execute(
            "SELECT 1 FROM memory_items WHERE id = ?", (memory_id,)
        ).fetchone()
        if row is None:
            raise MemoryNotFoundError(f"memory {memory_id!r} does not exist")

    def upsert(self, anchor: MemoryAnchor) -> None:
        self._require_write()
        self._require_memory(anchor.memory_id)
        self.connection.execute(
            f"""
            INSERT INTO memory_anchors ({_COLUMNS})
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT (memory_id, relative_path, qualified_name) DO UPDATE SET
                tenant_id = excluded.tenant_id,
                project_id = excluded.project_id,
                file_sha256 = excluded.file_sha256,
                created_at = excluded.created_at
            """,
            (
                anchor.memory_id,
                anchor.tenant_id,
                anchor.project_id,
                anchor.relative_path,
                anchor.qualified_name,
                anchor.file_sha256,
                canonical_utc_text(anchor.created_at),
            ),
        )

    def list_for_memory(self, memory_id: str) -> list[MemoryAnchor]:
        rows = self.connection.execute(
            f"""
            SELECT {_COLUMNS} FROM memory_anchors
            WHERE memory_id = ?
            ORDER BY relative_path, qualified_name, rowid
            """,
            (memory_id,),
        ).fetchall()
        return [_anchor_from_row(row) for row in rows]

    def list_for_scope(self, *, tenant_id: str, project_id: str) -> list[MemoryAnchor]:
        rows = self.connection.execute(
            f"""
            SELECT {_COLUMNS} FROM memory_anchors
            WHERE tenant_id = ? AND project_id = ?
            ORDER BY relative_path, qualified_name, memory_id
            """,
            (tenant_id, project_id),
        ).fetchall()
        return [_anchor_from_row(row) for row in rows]

    def delete_for_memory(self, memory_id: str) -> int:
        self._require_write()
        cursor = self.connection.execute(
            "DELETE FROM memory_anchors WHERE memory_id = ?", (memory_id,)
        )
        return max(cursor.rowcount, 0)
