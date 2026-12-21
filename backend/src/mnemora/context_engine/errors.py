"""Typed domain errors for the context engine (S4, S5, S11)."""


class ContextEngineError(Exception):
    """Base class for context engine domain errors."""


class ContextValidationError(ValueError, ContextEngineError):
    """Raised when a context request or package violates a domain invariant."""


class ContextBuildError(ContextEngineError):
    """Raised when every enabled retrieval channel fails in one context build."""


class SemanticChannelUnavailableError(ContextEngineError):
    """Semantic channel is configured but its adapter cannot run for this build.

    `reason` is the stable, sanitized channel reason reported in diagnostics;
    it never carries an exception message. The channel is reported as
    `used=false` with that reason, no per-build warning is logged and the
    build is not failed when other channels are disabled, matching the
    degradation of a missing semantic adapter.
    """

    def __init__(self, reason: str) -> None:
        self.reason = reason
        super().__init__(reason)
