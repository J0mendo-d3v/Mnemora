"""SQLite FTS5 index adapter kept in sync by the Curator transaction (D6)."""

from typing import ClassVar

from mnemora.infra.sqlite.memory_authorization import MemoryWriteRepository
from mnemora.memory.enums import MemoryState


class SqliteMemoryIndexRepository(MemoryWriteRepository):
    """Writes the FTS index row for one memory inside the active transaction."""

    tables: ClassVar[tuple[str, ...]] = ("memory_fts",)

    def index(
        self,
        *,
        memory_id: str,
        tenant_id: str,
        project_id: str,
        state: MemoryState,
        content: str,
    ) -> None:
        self._require_write()
        self.remove(memory_id)
        self.connection.execute(
            """
            INSERT INTO memory_fts (memory_id, tenant_id, project_id, state, content)
            VALUES (?, ?, ?, ?, ?)
            """,
            (memory_id, tenant_id, project_id, state.value, content),
        )

    def update_state(self, memory_id: str, state: MemoryState) -> None:
        self._require_write()
        self.connection.execute(
            "UPDATE memory_fts SET state = ? WHERE memory_id = ?",
            (state.value, memory_id),
        )

    def remove(self, memory_id: str) -> int:
        self._require_write()
        cursor = self.connection.execute("DELETE FROM memory_fts WHERE memory_id = ?", (memory_id,))
        return max(cursor.rowcount, 0)
