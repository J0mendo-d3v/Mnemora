"""SQLite cleanup of memory vectors and unreferenced cache entries (S9, D6)."""

from typing import ClassVar

from mnemora.embeddings.cache_key import embedding_cache_key
from mnemora.embeddings.normalization import normalize_text
from mnemora.infra.sqlite.embedding_cache import SqliteEmbeddingCacheRepository
from mnemora.infra.sqlite.embedding_profiles import SqliteEmbeddingProfileRepository
from mnemora.infra.sqlite.embedding_vectors import SqliteEmbeddingVectorStore
from mnemora.infra.sqlite.repository import Repository


class SqliteMemoryEmbeddingCleanup(Repository):
    """Removes a deleted memory's vectors and its unshared cache entries in place."""

    tables: ClassVar[tuple[str, ...]] = (
        "embedding_vectors",
        "embedding_cache",
        "embedding_profiles",
    )

    def remove_for_memory(self, memory_id: str) -> None:
        """Delete all versions/profiles vectors and cache keys only this memory reaches."""
        SqliteEmbeddingVectorStore(self.connection).delete_by_memory(memory_id)
        contents = [
            str(row["content"])
            for row in self.connection.execute(
                """
                SELECT content FROM memory_versions
                WHERE memory_id = ? ORDER BY version_number, rowid
                """,
                (memory_id,),
            ).fetchall()
        ]
        if not contents:
            return
        profiles = SqliteEmbeddingProfileRepository(self.connection).list_all()
        if not profiles:
            return
        other_normalized = {
            normalize_text(str(row["content"]))
            for row in self.connection.execute(
                """
                SELECT DISTINCT mv.content
                FROM memory_versions AS mv
                JOIN memory_items AS mi ON mi.id = mv.memory_id
                WHERE mv.memory_id <> ? AND mi.state <> 'DELETED'
                """,
                (memory_id,),
            ).fetchall()
        }
        cache = SqliteEmbeddingCacheRepository(self.connection)
        for content in contents:
            if normalize_text(content) in other_normalized:
                continue
            for profile in profiles:
                cache.delete(embedding_cache_key(content, profile))


__all__ = ["SqliteMemoryEmbeddingCleanup"]
