"""SQLite adapter for the exact embedding cache (spec 8.5, D4, D5)."""

from datetime import UTC, datetime
from typing import ClassVar

from mnemora.embeddings.vectors import EmbeddingVector
from mnemora.infra.sqlite.repository import Repository


class SqliteEmbeddingCacheRepository(Repository):
    """Stores exact-profile vectors as float32 little-endian BLOBs (D4)."""

    tables: ClassVar[tuple[str, ...]] = ("embedding_cache",)

    def get(self, cache_key: str) -> EmbeddingVector | None:
        row = self.connection.execute(
            """
            SELECT profile_id, dimensions, vector
            FROM embedding_cache
            WHERE cache_key = ?
            """,
            (cache_key,),
        ).fetchone()
        if row is None:
            return None
        return EmbeddingVector.from_bytes(
            profile_id=str(row["profile_id"]),
            payload=bytes(row["vector"]),
            dimensions=int(row["dimensions"]),
        )

    def put(self, cache_key: str, vector: EmbeddingVector) -> None:
        self.connection.execute(
            """
            INSERT INTO embedding_cache (
                cache_key, profile_id, dimensions, vector, created_at
            ) VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(cache_key) DO UPDATE SET
                profile_id = excluded.profile_id,
                dimensions = excluded.dimensions,
                vector = excluded.vector,
                created_at = excluded.created_at
            """,
            (
                cache_key,
                vector.profile_id,
                vector.dimensions,
                vector.to_bytes(),
                datetime.now(UTC).isoformat(),
            ),
        )

    def delete(self, cache_key: str) -> None:
        self.connection.execute("DELETE FROM embedding_cache WHERE cache_key = ?", (cache_key,))
