"""Typed domain errors for the memory context (spec 7.2, 7.3)."""


class MemoryDomainError(Exception):
    """Base class for memory domain errors."""


class MemoryValidationError(MemoryDomainError):
    """Raised when memory input violates a domain invariant."""


class InvalidMemoryScopeError(MemoryValidationError):
    """Raised when a memory's project scope does not match its type."""


class SecretContentError(MemoryValidationError):
    """Raised when content looks like a secret and must not be stored (S8)."""


class MemoryNotFoundError(MemoryDomainError):
    """Raised when a referenced memory or lineage row does not exist."""


class MemoryConstraintError(MemoryDomainError):
    """Raised when a storage constraint rejects a memory write."""


class MemoryStorageUnavailableError(MemoryDomainError):
    """Raised when SQLite is locked or busy and the request can be retried."""


class DuplicateMemoryError(MemoryConstraintError):
    """Raised when a memory collides with an existing dedup identity."""


class InvalidMemoryTransitionError(MemoryDomainError):
    """Raised when a memory state transition is not allowed."""


class MemoryWriteNotAuthorized(MemoryDomainError):
    """Raised when a memory write lacks the Curator write capability."""


class MemoryConsentRequiredError(MemoryDomainError):
    """Raised when a destructive delete lacks a valid recorded consent approval."""


class MemoryIdempotencyConflictError(MemoryDomainError):
    """Raised when an idempotency key is reused for a different operation request."""
