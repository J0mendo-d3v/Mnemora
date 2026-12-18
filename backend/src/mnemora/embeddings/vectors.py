"""Embedding vector value type with float32 little-endian storage (D3, D4, S6)."""

import math
import sys
from array import array
from dataclasses import dataclass

from mnemora.embeddings.errors import (
    EmbeddingDimensionError,
    EmbeddingProfileMismatchError,
    EmbeddingValidationError,
)
from mnemora.embeddings.profile import EMBEDDING_DIMENSIONS, EmbeddingProfile

_FLOAT32_BYTES = 4


def _round_to_float32(values: tuple[float, ...]) -> tuple[float, ...]:
    return tuple(float(value) for value in array("f", values))


@dataclass(frozen=True, slots=True)
class EmbeddingVector:
    """A float32 vector bound to the profile that produced it."""

    profile_id: str
    values: tuple[float, ...]
    dimensions: int = EMBEDDING_DIMENSIONS

    def __post_init__(self) -> None:
        if not self.profile_id:
            raise EmbeddingValidationError("vector.profile_id must not be empty")
        if isinstance(self.dimensions, bool) or self.dimensions < 1:
            raise EmbeddingDimensionError(
                f"vector.dimensions must be a positive integer, got {self.dimensions}"
            )
        if len(self.values) != self.dimensions:
            raise EmbeddingDimensionError(
                f"expected {self.dimensions} values, got {len(self.values)}"
            )
        if any(not math.isfinite(float(value)) for value in self.values):
            raise EmbeddingValidationError("vector values must be finite")
        object.__setattr__(self, "values", _round_to_float32(self.values))

    def ensure_compatible(self, profile: EmbeddingProfile) -> None:
        """Reject vectors from any profile other than `profile` (S6)."""
        if self.profile_id != profile.profile_id or self.dimensions != profile.dimensions:
            raise EmbeddingProfileMismatchError(
                f"vector profile {self.profile_id} ({self.dimensions}d) is incompatible "
                f"with profile {profile.profile_id} ({profile.dimensions}d)"
            )

    def to_bytes(self) -> bytes:
        """Serialize as little-endian float32 bytes (D4)."""
        payload = array("f", self.values)
        if sys.byteorder != "little":
            payload.byteswap()
        return payload.tobytes()

    @classmethod
    def from_bytes(
        cls,
        *,
        profile_id: str,
        payload: bytes,
        dimensions: int = EMBEDDING_DIMENSIONS,
    ) -> "EmbeddingVector":
        """Parse little-endian float32 bytes into a validated vector."""
        expected = dimensions * _FLOAT32_BYTES
        if len(payload) != expected:
            raise EmbeddingDimensionError(
                f"expected {expected} bytes for {dimensions} float32 values, got {len(payload)}"
            )
        values = array("f")
        values.frombytes(payload)
        if sys.byteorder != "little":
            values.byteswap()
        return cls(profile_id=profile_id, values=tuple(values), dimensions=dimensions)
