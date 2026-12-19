"""Typed domain errors for the context engine (S4, S5, S11)."""


class ContextEngineError(Exception):
    """Base class for context engine domain errors."""


class ContextValidationError(ValueError, ContextEngineError):
    """Raised when a context request or package violates a domain invariant."""


class ContextBuildError(ContextEngineError):
    """Raised when every enabled retrieval channel fails in one context build."""
