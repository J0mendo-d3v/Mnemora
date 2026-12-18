"""Embedding profile model pinning model, runtime and preprocessing (S4, S6)."""

from dataclasses import dataclass

from mnemora.embeddings.errors import EmbeddingDimensionError, EmbeddingValidationError
from mnemora.embeddings.hashing import length_prefixed_sha256

EMBEDDING_DIMENSIONS = 384

_REQUIRED_TEXT_FIELDS = (
    "provider_id",
    "model_id",
    "model_revision",
    "tokenizer_revision",
    "runtime",
    "precision",
    "normalization",
    "task_type",
    "preprocessing_version",
    "chunking_version",
)


@dataclass(frozen=True, slots=True)
class EmbeddingProfile:
    """Configuration that produced a vector; incompatible profiles never mix (S6)."""

    provider_id: str
    model_id: str
    model_revision: str
    tokenizer_revision: str
    runtime: str
    precision: str
    normalization: str
    task_type: str
    preprocessing_version: str
    chunking_version: str
    dimensions: int = EMBEDDING_DIMENSIONS

    def __post_init__(self) -> None:
        for name in _REQUIRED_TEXT_FIELDS:
            value = getattr(self, name)
            if not isinstance(value, str) or not value.strip():
                raise EmbeddingValidationError(f"profile.{name} must be a non-empty string")
        if isinstance(self.dimensions, bool) or self.dimensions < 1:
            raise EmbeddingDimensionError(
                f"profile.dimensions must be a positive integer, got {self.dimensions}"
            )

    @property
    def profile_id(self) -> str:
        """Deterministic identity over every field that changes embedding output."""
        return length_prefixed_sha256(
            (
                self.provider_id,
                self.model_id,
                self.model_revision,
                self.tokenizer_revision,
                self.runtime,
                self.precision,
                str(self.dimensions),
                self.normalization,
                self.task_type,
                self.preprocessing_version,
                self.chunking_version,
            )
        )
