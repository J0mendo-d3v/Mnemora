"""Typed domain errors for the capture journal (S6, S7; D3)."""


class CaptureDomainError(Exception):
    """Base class for capture domain errors."""


class CaptureValidationError(CaptureDomainError):
    """Raised when capture input violates a domain invariant."""


class CaptureLimitError(CaptureValidationError):
    """Raised when capture input exceeds a documented size or count limit."""
