"""Capability guard shared by SQLite memory write repositories (spec 7.3, R-B7)."""

import sqlite3

from mnemora.infra.sqlite.repository import Repository
from mnemora.memory.authorization import MemoryWriteCapability, require_memory_write_capability


class MemoryWriteRepository(Repository):
    """Repository base that checks the Curator write capability before writes."""

    def __init__(
        self,
        connection: sqlite3.Connection,
        *,
        capability: MemoryWriteCapability | None = None,
    ) -> None:
        super().__init__(connection)
        self._capability = capability

    def _require_write(self) -> None:
        require_memory_write_capability(self._capability)
