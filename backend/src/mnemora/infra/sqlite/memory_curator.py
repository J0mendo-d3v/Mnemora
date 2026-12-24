"""Composition helper that wires the Curator over the SQLite memory unit of work."""

import sqlite3

from mnemora.curator.relations import RelationSemanticCandidates
from mnemora.curator.service import CuratorService
from mnemora.infra.sqlite.memory_uow import SqliteMemoryUnitOfWork
from mnemora.memory.ports import MemoryVersionIndexer


def build_memory_curator(
    connection: sqlite3.Connection,
    *,
    embedding_index: MemoryVersionIndexer | None = None,
    semantic_relations: RelationSemanticCandidates | None = None,
) -> CuratorService:
    """Build the Curator service; callers never touch memory write ports directly."""
    return CuratorService(
        SqliteMemoryUnitOfWork(connection),
        embedding_index=embedding_index,
        semantic_relations=semantic_relations,
    )
