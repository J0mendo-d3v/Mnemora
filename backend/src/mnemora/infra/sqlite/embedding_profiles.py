"""SQLite adapter for registered embedding profiles (spec 8.4, D5)."""

import sqlite3
from datetime import UTC, datetime
from typing import ClassVar

from mnemora.embeddings.profile import EmbeddingProfile
from mnemora.infra.sqlite.repository import Repository

_PROFILE_COLUMNS = (
    "profile_id, provider_id, model_id, model_revision, tokenizer_revision, "
    "runtime, precision, dimensions, normalization, task_type, "
    "preprocessing_version, chunking_version"
)


def _profile_from_row(row: sqlite3.Row) -> EmbeddingProfile:
    return EmbeddingProfile(
        provider_id=str(row["provider_id"]),
        model_id=str(row["model_id"]),
        model_revision=str(row["model_revision"]),
        tokenizer_revision=str(row["tokenizer_revision"]),
        runtime=str(row["runtime"]),
        precision=str(row["precision"]),
        dimensions=int(row["dimensions"]),
        normalization=str(row["normalization"]),
        task_type=str(row["task_type"]),
        preprocessing_version=str(row["preprocessing_version"]),
        chunking_version=str(row["chunking_version"]),
    )


class SqliteEmbeddingProfileRepository(Repository):
    """Stores each deterministic embedding profile once."""

    tables: ClassVar[tuple[str, ...]] = ("embedding_profiles",)

    def save(self, profile: EmbeddingProfile) -> None:
        self.connection.execute(
            f"""
            INSERT INTO embedding_profiles ({_PROFILE_COLUMNS}, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(profile_id) DO NOTHING
            """,
            (
                profile.profile_id,
                profile.provider_id,
                profile.model_id,
                profile.model_revision,
                profile.tokenizer_revision,
                profile.runtime,
                profile.precision,
                profile.dimensions,
                profile.normalization,
                profile.task_type,
                profile.preprocessing_version,
                profile.chunking_version,
                datetime.now(UTC).isoformat(),
            ),
        )

    def get(self, profile_id: str) -> EmbeddingProfile | None:
        row = self.connection.execute(
            f"SELECT {_PROFILE_COLUMNS} FROM embedding_profiles WHERE profile_id = ?",
            (profile_id,),
        ).fetchone()
        return None if row is None else _profile_from_row(row)

    def list_all(self) -> list[EmbeddingProfile]:
        rows = self.connection.execute(
            f"SELECT {_PROFILE_COLUMNS} FROM embedding_profiles ORDER BY profile_id"
        ).fetchall()
        return [_profile_from_row(row) for row in rows]
