"""SQLite adapter for profile-scoped exact vectors via SQLite-Vector (S8, D5)."""

from __future__ import annotations

import sqlite3
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import ClassVar

from mnemora.embeddings.errors import EmbeddingProfileMismatchError
from mnemora.embeddings.profile import EMBEDDING_DIMENSIONS, EmbeddingProfile
from mnemora.embeddings.vector_store import VectorSearchHit
from mnemora.embeddings.vectors import EmbeddingVector
from mnemora.infra.sqlite.embedding_profiles import SqliteEmbeddingProfileRepository
from mnemora.infra.sqlite.error_translation import translate_storage_errors
from mnemora.infra.sqlite.repository import Repository
from mnemora.infra.sqlite.sqlite_vector import (
    FULL_SCAN_MODULE,
    INIT_FUNCTION,
    load_vector_extension,
)
from mnemora.memory.enums import MemoryState
from mnemora.memory.errors import MemoryNotFoundError


class SqliteEmbeddingVectorStore(Repository):
    """Stores one float32 vector per memory version and profile (D5)."""

    tables: ClassVar[tuple[str, ...]] = ("embedding_vectors", "embedding_profiles")

    def __init__(self, connection: sqlite3.Connection) -> None:
        super().__init__(connection)
        load_vector_extension(self.connection)
        self._vector_initialized = False

    def upsert(
        self,
        *,
        memory_version_id: str,
        vector: EmbeddingVector,
        profile: EmbeddingProfile,
    ) -> None:
        self._ensure_profile(profile, vector)
        with translate_storage_errors():
            version = self.connection.execute(
                "SELECT tenant_id, project_id FROM memory_versions WHERE id = ?",
                (memory_version_id,),
            ).fetchone()
            if version is None:
                raise MemoryNotFoundError(f"memory version {memory_version_id!r} does not exist")
            SqliteEmbeddingProfileRepository(self.connection).save(profile)
            now = datetime.now(UTC).isoformat()
            self.connection.execute(
                """
                INSERT INTO embedding_vectors (
                    memory_version_id, profile_id, tenant_id, project_id,
                    dimensions, vector, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(memory_version_id, profile_id) DO UPDATE SET
                    dimensions = excluded.dimensions,
                    vector = excluded.vector,
                    updated_at = excluded.updated_at
                """,
                (
                    memory_version_id,
                    profile.profile_id,
                    str(version["tenant_id"]),
                    str(version["project_id"]),
                    vector.dimensions,
                    vector.to_bytes(),
                    now,
                    now,
                ),
            )

    def get(
        self,
        *,
        memory_version_id: str,
        profile: EmbeddingProfile,
    ) -> EmbeddingVector | None:
        self._ensure_profile(profile)
        with translate_storage_errors():
            row = self.connection.execute(
                """
                SELECT profile_id, dimensions, vector
                FROM embedding_vectors
                WHERE memory_version_id = ? AND profile_id = ?
                """,
                (memory_version_id, profile.profile_id),
            ).fetchone()
        if row is None:
            return None
        vector = EmbeddingVector.from_bytes(
            profile_id=str(row["profile_id"]),
            payload=bytes(row["vector"]),
            dimensions=int(row["dimensions"]),
        )
        vector.ensure_compatible(profile)
        return vector

    def delete_by_memory(self, memory_id: str) -> int:
        with translate_storage_errors():
            cursor = self.connection.execute(
                """
                DELETE FROM embedding_vectors
                WHERE memory_version_id IN (
                    SELECT id FROM memory_versions WHERE memory_id = ?
                )
                """,
                (memory_id,),
            )
        return max(cursor.rowcount, 0)

    def search(
        self,
        *,
        query_vector: EmbeddingVector,
        profile: EmbeddingProfile,
        tenant_id: str = "default",
        project_id: str,
        states: Sequence[MemoryState] = (MemoryState.ACTIVE,),
        limit: int = 10,
    ) -> list[VectorSearchHit]:
        self._ensure_profile(profile, query_vector)
        if limit < 1:
            raise ValueError(f"limit must be positive, got {limit}")
        allowed_states = tuple(state for state in states if state is not MemoryState.DELETED)
        if not allowed_states:
            return []
        self._ensure_vector_context(profile)
        placeholders = ", ".join("?" for _ in allowed_states)
        with translate_storage_errors():
            rows = self.connection.execute(
                f"""
                SELECT
                    mv.memory_id AS memory_id,
                    ev.memory_version_id AS memory_version_id,
                    ev.profile_id AS profile_id,
                    scan.distance AS distance
                FROM {FULL_SCAN_MODULE}('embedding_vectors', 'vector', ?) AS scan
                JOIN embedding_vectors AS ev ON ev.rowid = scan.id
                JOIN memory_versions AS mv ON mv.id = ev.memory_version_id
                JOIN memory_items AS mi ON mi.id = mv.memory_id
                WHERE ev.profile_id = ?
                  AND mi.tenant_id = ?
                  AND mi.project_id = ?
                  AND mi.state IN ({placeholders})
                  AND mi.state <> 'DELETED'
                  AND mi.current_version_id = mv.id
                ORDER BY scan.distance ASC, ev.memory_version_id ASC
                LIMIT ?
                """,
                (
                    query_vector.to_bytes(),
                    profile.profile_id,
                    tenant_id,
                    project_id,
                    *(state.value for state in allowed_states),
                    limit,
                ),
            ).fetchall()
        return [
            VectorSearchHit(
                memory_id=str(row["memory_id"]),
                memory_version_id=str(row["memory_version_id"]),
                profile_id=str(row["profile_id"]),
                score=1.0 - float(row["distance"]),
            )
            for row in rows
        ]

    def _ensure_vector_context(self, profile: EmbeddingProfile) -> None:
        if self._vector_initialized:
            return
        options = f"type=FLOAT32,dimension={profile.dimensions},distance=COSINE"
        self.connection.execute(
            f"SELECT {INIT_FUNCTION}('embedding_vectors', 'vector', ?)",
            (options,),
        ).fetchall()
        self._vector_initialized = True

    @staticmethod
    def _ensure_profile(
        profile: EmbeddingProfile,
        vector: EmbeddingVector | None = None,
    ) -> None:
        if profile.dimensions != EMBEDDING_DIMENSIONS:
            raise EmbeddingProfileMismatchError(
                f"vector store requires {EMBEDDING_DIMENSIONS}-dimensional profiles, "
                f"got profile {profile.profile_id} ({profile.dimensions}d)"
            )
        if vector is not None:
            vector.ensure_compatible(profile)


__all__ = ["SqliteEmbeddingVectorStore"]
