"""SQLite cleanup of memory vectors and unreferenced cache entries (S9, D6)."""

from typing import ClassVar

from mnemora.embeddings.cache_key import embedding_cache_key
from mnemora.embeddings.normalization import embedding_content_hash
from mnemora.infra.sqlite.embedding_cache import SqliteEmbeddingCacheRepository
from mnemora.infra.sqlite.embedding_profiles import SqliteEmbeddingProfileRepository
from mnemora.infra.sqlite.embedding_vectors import SqliteEmbeddingVectorStore
from mnemora.infra.sqlite.memory_authorization import MemoryWriteRepository


class SqliteMemoryEmbeddingCleanup(MemoryWriteRepository):
    """Removes a deleted memory's vectors and its unshared cache entries in place."""

    tables: ClassVar[tuple[str, ...]] = (
        "embedding_vectors",
        "embedding_cache",
        "embedding_profiles",
    )

    def remove_for_memory(self, memory_id: str) -> tuple[int, int]:
        """Delete vectors and cache keys only this memory reaches; return counts."""
        self._require_write()
        vectors_deleted = SqliteEmbeddingVectorStore(self.connection).delete_by_memory(memory_id)
        cache_deleted = 0
        versions = self.connection.execute(
            """
            SELECT content, embedding_content_hash FROM memory_versions
            WHERE memory_id = ? ORDER BY version_number, rowid
            """,
            (memory_id,),
        ).fetchall()
        if not versions:
            return vectors_deleted, cache_deleted
        profiles = SqliteEmbeddingProfileRepository(self.connection).list_all()
        if not profiles:
            return vectors_deleted, cache_deleted
        cache = SqliteEmbeddingCacheRepository(self.connection)
        for row in versions:
            content = str(row["content"])
            content_hash = str(row["embedding_content_hash"]) or embedding_content_hash(content)
            shared = self.connection.execute(
                """
                SELECT 1
                FROM memory_versions AS mv
                JOIN memory_items AS mi ON mi.id = mv.memory_id
                WHERE mv.embedding_content_hash = ?
                  AND mv.memory_id <> ?
                  AND mi.state <> 'DELETED'
                LIMIT 1
                """,
                (content_hash, memory_id),
            ).fetchone()
            if shared is not None:
                continue
            for profile in profiles:
                cache_key = embedding_cache_key(content, profile)
                if cache.get(cache_key) is None:
                    continue
                cache.delete(cache_key)
                cache_deleted += 1
        return vectors_deleted, cache_deleted


__all__ = ["SqliteMemoryEmbeddingCleanup"]
