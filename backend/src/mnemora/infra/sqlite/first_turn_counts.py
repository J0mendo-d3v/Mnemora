"""Read-only SQLite adapter for the first-turn signal counts (W6, S7).

Both counts are computed in one read snapshot: pending proposals of the project
and approved (`ACTIVE`) memories of the project whose anchored code changed,
using the same anchor hash comparison the context staleness marker and the code
guide use (stored anchor hash against the indexed file hash, or a missing
indexed file). No text of a proposal or memory is read.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from typing import ClassVar

from mnemora.code_intel.index_ports import Clock, SystemClock
from mnemora.infra.sqlite.error_translation import translate_storage_errors
from mnemora.infra.sqlite.repository import Repository
from mnemora.memory.first_turn import FirstTurnCounts
from mnemora.memory.validity import canonical_utc_text


@contextmanager
def _read_snapshot(connection: sqlite3.Connection) -> Iterator[sqlite3.Connection]:
    """Hold one deferred read transaction so both counts share a WAL snapshot."""
    if connection.in_transaction:
        yield connection
        return
    connection.execute("BEGIN")
    try:
        yield connection
    except BaseException:
        connection.execute("ROLLBACK")
        raise
    else:
        connection.execute("COMMIT")


class SqliteFirstTurnCountsPort(Repository):
    """SQLite read-only port for the two first-turn signal counts."""

    tables: ClassVar[tuple[str, ...]] = (
        "memory_proposals",
        "memory_items",
        "memory_anchors",
        "code_files",
    )

    def __init__(self, connection: sqlite3.Connection, *, clock: Clock | None = None) -> None:
        super().__init__(connection)
        self._clock: Clock = clock if clock is not None else SystemClock()

    def read(self, *, tenant_id: str, project_id: str) -> FirstTurnCounts:
        now_text = canonical_utc_text(self._clock.now())
        with translate_storage_errors(), _read_snapshot(self.connection):
            proposals_row = self.connection.execute(
                """
                SELECT COUNT(*) FROM memory_proposals
                WHERE tenant_id = ? AND project_id = ? AND status = 'PENDING'
                """,
                (tenant_id, project_id),
            ).fetchone()
            changed_row = self.connection.execute(
                """
                SELECT COUNT(DISTINCT memory_anchors.memory_id)
                FROM memory_anchors
                JOIN memory_items
                  ON memory_items.id = memory_anchors.memory_id
                 AND memory_items.tenant_id = memory_anchors.tenant_id
                 AND memory_items.project_id = memory_anchors.project_id
                LEFT JOIN code_files
                  ON code_files.tenant_id = memory_anchors.tenant_id
                 AND code_files.project_id = memory_anchors.project_id
                 AND code_files.relative_path = memory_anchors.relative_path
                WHERE memory_anchors.tenant_id = ?
                  AND memory_anchors.project_id = ?
                  AND memory_items.state = 'ACTIVE'
                  AND (memory_items.valid_from IS NULL OR memory_items.valid_from <= ?)
                  AND (memory_items.valid_to IS NULL OR memory_items.valid_to > ?)
                  AND (code_files.sha256 IS NULL OR code_files.sha256 <> memory_anchors.file_sha256)
                """,
                (tenant_id, project_id, now_text, now_text),
            ).fetchone()
        return FirstTurnCounts(
            pending_proposals=0 if proposals_row is None else int(proposals_row[0]),
            changed_anchored_memories=0 if changed_row is None else int(changed_row[0]),
        )


__all__ = ["SqliteFirstTurnCountsPort"]
