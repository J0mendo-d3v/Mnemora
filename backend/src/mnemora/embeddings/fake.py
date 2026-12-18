"""Deterministic hash-seeded fake provider for unit and integration tests (D7)."""

import hashlib
import math
from array import array
from collections.abc import Sequence

from mnemora.embeddings.errors import EmbeddingProfileMismatchError
from mnemora.embeddings.normalization import normalize_text
from mnemora.embeddings.ports import EmbeddingHealth
from mnemora.embeddings.profile import EmbeddingProfile
from mnemora.embeddings.vectors import EmbeddingVector

FAKE_PROFILE = EmbeddingProfile(
    provider_id="fake-hash",
    model_id="fake-hash-embedding",
    model_revision="0" * 40,
    tokenizer_revision="0" * 40,
    runtime="fake-cpu",
    precision="fp32",
    normalization="l2",
    task_type="semantic_search",
    preprocessing_version="fake-nfkc-l2-v1",
    chunking_version="fixed-512-tokens-v1",
)


class FakeEmbeddingProvider:
    """Deterministic L2-normalized 384-dimensional provider backed by shake_256."""

    def __init__(self, profile: EmbeddingProfile = FAKE_PROFILE) -> None:
        self._profile = profile

    def get_profile(self) -> EmbeddingProfile:
        return self._profile

    def health_check(self) -> EmbeddingHealth:
        return EmbeddingHealth(
            healthy=True,
            provider_id=self._profile.provider_id,
            model_id=self._profile.model_id,
            model_revision=self._profile.model_revision,
            runtime=self._profile.runtime,
            precision=self._profile.precision,
            dimensions=self._profile.dimensions,
        )

    def embed_documents(
        self, items: Sequence[str], profile: EmbeddingProfile
    ) -> list[EmbeddingVector]:
        self._require_profile(profile)
        return [self._vector(text, profile) for text in items]

    def embed_query(self, query: str, profile: EmbeddingProfile) -> EmbeddingVector:
        self._require_profile(profile)
        return self._vector(query, profile)

    def _require_profile(self, profile: EmbeddingProfile) -> None:
        if profile.profile_id != self._profile.profile_id:
            raise EmbeddingProfileMismatchError(
                f"fake provider profile {self._profile.profile_id} does not match "
                f"requested profile {profile.profile_id}"
            )

    def _vector(self, text: str, profile: EmbeddingProfile) -> EmbeddingVector:
        dimensions = profile.dimensions
        seed = f"{profile.model_id}\x00{normalize_text(text)}".encode()
        raw = hashlib.shake_256(seed).digest(dimensions * 4)
        values = array(
            "f",
            (
                int.from_bytes(raw[offset : offset + 4], "little", signed=True) / 2**31
                for offset in range(0, len(raw), 4)
            ),
        )
        norm = math.sqrt(sum(value * value for value in values)) or 1.0
        normalized = tuple(value / norm for value in values)
        return EmbeddingVector(
            profile_id=profile.profile_id, values=normalized, dimensions=dimensions
        )


__all__ = ["FAKE_PROFILE", "FakeEmbeddingProvider"]
