"""SQLite persistence for outcome feedback signals (S10, S12)."""

from __future__ import annotations

import sqlite3
from typing import ClassVar

from mnemora.infra.sqlite.memory_authorization import MemoryWriteRepository
from mnemora.memory.entities import MemoryFeedback
from mnemora.memory.enums import FeedbackOutcome, SourceTrust
from mnemora.memory.validity import canonical_utc_text, parse_utc_text

_COLUMNS = "id, memory_id, tenant_id, project_id, session_id, outcome, source_trust, created_at"


def _feedback_from_row(row: sqlite3.Row) -> MemoryFeedback:
    return MemoryFeedback(
        id=str(row["id"]),
        memory_id=str(row["memory_id"]),
        tenant_id=str(row["tenant_id"]),
        project_id=str(row["project_id"]),
        session_id=str(row["session_id"]),
        outcome=FeedbackOutcome(str(row["outcome"])),
        source_trust=SourceTrust(str(row["source_trust"])),
        created_at=parse_utc_text(str(row["created_at"])),
    )


class SqliteMemoryFeedbackRepository(MemoryWriteRepository):
    """SQLite persistence for `memory_feedback` rows."""

    tables: ClassVar[tuple[str, ...]] = ("memory_feedback",)

    def add(self, feedback: MemoryFeedback) -> None:
        self._require_write()
        self.connection.execute(
            f"""
            INSERT INTO memory_feedback ({_COLUMNS})
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                feedback.id,
                feedback.memory_id,
                feedback.tenant_id,
                feedback.project_id,
                feedback.session_id,
                feedback.outcome.value,
                feedback.source_trust.value,
                canonical_utc_text(feedback.created_at),
            ),
        )

    def get(
        self,
        *,
        tenant_id: str,
        project_id: str,
        memory_id: str,
        session_id: str,
        outcome: FeedbackOutcome,
    ) -> MemoryFeedback | None:
        row = self.connection.execute(
            f"""
            SELECT {_COLUMNS} FROM memory_feedback
            WHERE tenant_id = ? AND project_id = ? AND memory_id = ?
              AND session_id = ? AND outcome = ?
            """,
            (tenant_id, project_id, memory_id, session_id, outcome.value),
        ).fetchone()
        return None if row is None else _feedback_from_row(row)

    def list_for_memory(self, memory_id: str) -> list[MemoryFeedback]:
        rows = self.connection.execute(
            f"""
            SELECT {_COLUMNS} FROM memory_feedback
            WHERE memory_id = ? ORDER BY created_at, rowid
            """,
            (memory_id,),
        ).fetchall()
        return [_feedback_from_row(row) for row in rows]

    def list_for_scope(
        self, *, tenant_id: str, project_id: str, limit: int
    ) -> list[MemoryFeedback]:
        rows = self.connection.execute(
            f"""
            SELECT {_COLUMNS} FROM memory_feedback
            WHERE tenant_id = ? AND project_id = ?
            ORDER BY created_at DESC, id DESC
            LIMIT ?
            """,
            (tenant_id, project_id, limit),
        ).fetchall()
        return [_feedback_from_row(row) for row in rows]

    def delete_for_memory(self, memory_id: str) -> int:
        self._require_write()
        cursor = self.connection.execute(
            "DELETE FROM memory_feedback WHERE memory_id = ?", (memory_id,)
        )
        return max(cursor.rowcount, 0)

    def delete_for_session(self, *, tenant_id: str, project_id: str, session_id: str) -> int:
        self._require_write()
        cursor = self.connection.execute(
            """
            DELETE FROM memory_feedback
            WHERE tenant_id = ? AND project_id = ? AND session_id = ?
            """,
            (tenant_id, project_id, session_id),
        )
        return max(cursor.rowcount, 0)
