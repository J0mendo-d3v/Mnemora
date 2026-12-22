"""Typed domain errors for the embeddings context (spec 8.4, 8.5)."""


class EmbeddingDomainError(Exception):
    """Base class for embedding domain errors."""


class EmbeddingValidationError(EmbeddingDomainError):
    """Raised when embedding input violates a domain invariant."""


class EmbeddingDimensionError(EmbeddingValidationError):
    """Raised when a vector or profile has an invalid dimension count."""


class EmbeddingProfileMismatchError(EmbeddingDomainError):
    """Raised when vectors or providers of incompatible profiles are mixed (S6)."""


class EmbeddingProviderUnavailableError(EmbeddingDomainError):
    """Raised when the embedding runtime or its model files are unavailable."""


class EmbeddingVectorStoreUnavailableError(EmbeddingDomainError):
    """Raised when the SQLite vector store cannot be opened on a request."""


class EmbeddingModelUnavailableError(EmbeddingProviderUnavailableError):
    """Raised when the pinned model files are missing or fail manifest verification."""


class EmbeddingRuntimeUnavailableError(EmbeddingProviderUnavailableError):
    """Raised when the optional embedding runtime packages are not installed."""


class NoActiveEmbeddingProfileError(EmbeddingDomainError):
    """Raised when semantic search has no active embedding profile to use."""
