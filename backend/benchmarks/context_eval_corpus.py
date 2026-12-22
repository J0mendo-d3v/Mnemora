"""Seed the committed synthetic context relevance corpus through the Curator (D9)."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from mnemora.curator.service import CuratorService
from mnemora.embeddings.indexing import EmbeddingIndexService
from mnemora.embeddings.ports import EmbeddingProvider, EmbeddingQueryService
from mnemora.embeddings.service import CachedEmbeddingService
from mnemora.embeddings.vector_store import VectorStore
from mnemora.infra.sqlite.connection import connect
from mnemora.infra.sqlite.embedding_cache import SqliteEmbeddingCacheRepository
from mnemora.infra.sqlite.embedding_vectors import SqliteEmbeddingVectorStore
from mnemora.infra.sqlite.memory_uow import SqliteMemoryUnitOfWork
from mnemora.infra.sqlite.migrations import apply_migrations
from mnemora.memory.enums import Confidence, MemoryState, MemoryType
from mnemora.memory.ingest import IngestRequest
from mnemora.memory.normalization import content_hash

DATA_DIR = Path(__file__).resolve().parent / "data" / "context_eval"
MEMORIES_PATH = DATA_DIR / "memories.json"
QUERIES_PATH = DATA_DIR / "queries.json"

_STATE_ACTIONS: dict[MemoryState, str] = {
    MemoryState.ACTIVE: "promote",
    MemoryState.UNCERTAIN: "mark_uncertain",
    MemoryState.DEPRECATED: "deprecate",
    MemoryState.DELETED: "delete",
}


@dataclass(frozen=True, slots=True)
class SeededCorpus:
    """Seeded database handle with key-to-id mapping and wired semantic services."""

    memory_ids: dict[str, str]
    memories: tuple[dict[str, Any], ...]
    queries: tuple[dict[str, Any], ...]
    embeddings: EmbeddingQueryService | None
    vectors: VectorStore | None


def load_memories() -> tuple[dict[str, Any], ...]:
    """Load the committed memory corpus preserving file order."""
    loaded: Any = json.loads(MEMORIES_PATH.read_text(encoding="utf-8"))
    if not isinstance(loaded, list):
        raise ValueError("memories corpus must be a JSON list")
    return tuple(dict(item) for item in loaded)


def load_queries() -> tuple[dict[str, Any], ...]:
    """Load the committed judged queries preserving file order."""
    loaded: Any = json.loads(QUERIES_PATH.read_text(encoding="utf-8"))
    if not isinstance(loaded, list):
        raise ValueError("queries corpus must be a JSON list")
    return tuple(dict(item) for item in loaded)


def open_database(path: Path) -> sqlite3.Connection:
    """Open a migrated SQLite database at the requested path."""
    connection = connect(path, busy_timeout_ms=1000)
    apply_migrations(connection)
    return connection


def _observed_at(raw: str) -> datetime:
    value = datetime.fromisoformat(raw)
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def seed_corpus(
    connection: sqlite3.Connection,
    *,
    memories: Sequence[Mapping[str, Any]] | None = None,
    queries: Sequence[Mapping[str, Any]] | None = None,
    embedding_provider: EmbeddingProvider | None = None,
) -> SeededCorpus:
    """Ingest every corpus memory through the Curator and return key-to-id mapping."""
    loaded_memories = (
        load_memories() if memories is None else tuple(dict(item) for item in memories)
    )
    loaded_queries = load_queries() if queries is None else tuple(dict(item) for item in queries)
    embeddings: CachedEmbeddingService | None = None
    vectors: SqliteEmbeddingVectorStore | None = None
    indexer: EmbeddingIndexService | None = None
    if embedding_provider is not None:
        embeddings = CachedEmbeddingService(
            embedding_provider, SqliteEmbeddingCacheRepository(connection)
        )
        vectors = SqliteEmbeddingVectorStore(connection)
        indexer = EmbeddingIndexService(embeddings, vectors)
    curator = CuratorService(SqliteMemoryUnitOfWork(connection), embedding_index=indexer)
    memory_ids: dict[str, str] = {}
    for memory in loaded_memories:
        key = str(memory["key"])
        content = str(memory["text"])
        observed_at = _observed_at(str(memory["created"]))
        artifact = f"evidence:{key}"
        request = IngestRequest(
            tenant_id=str(memory["tenant"]),
            project_id=str(memory["project"]),
            memory_type=MemoryType.PROJECT_MEMORY,
            content=content,
            content_hash=content_hash(content),
            actor="benchmark",
            session_id="context-eval",
            harness="benchmark",
            event_type="observation",
            confidence=Confidence.HIGH,
            source_type=str(memory["source_kind"]),
            artifact_ref=artifact,
            evidence_type="artifact",
            evidence_refs=(artifact,),
            observed_at=observed_at,
            idempotency_key=f"ingest:{key}",
        )
        result = curator.ingest(request)
        target = MemoryState(str(memory["state"]))
        action = _STATE_ACTIONS.get(target)
        if action is not None and result.state is not target:
            if action == "delete":
                approval = curator.record_delete_approval(
                    result.memory_id, actor="benchmark", reason="benchmark corpus state"
                )
                curator.delete(result.memory_id, approval_id=approval.id)
            else:
                getattr(curator, action)(result.memory_id, actor="benchmark")
        memory_ids[key] = result.memory_id
    return SeededCorpus(
        memory_ids=memory_ids,
        memories=loaded_memories,
        queries=loaded_queries,
        embeddings=embeddings,
        vectors=vectors,
    )


__all__ = [
    "DATA_DIR",
    "MEMORIES_PATH",
    "QUERIES_PATH",
    "SeededCorpus",
    "load_memories",
    "load_queries",
    "open_database",
    "seed_corpus",
]
