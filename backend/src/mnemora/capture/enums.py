"""Enumerations for the capture journal (S6, S7; D3)."""

from enum import StrEnum


class CaptureEventType(StrEnum):
    """Lifecycle events accepted by the Phase 5 capture journal (D3).

    ``SESSION_STARTED`` is a documented extension of the spec event list (the
    adapter maps the Pi ``session_start`` hook to it). Every other spec event
    that a hook cannot confirm, such as ``TASK_COMPLETED``, ``TEST_RESULT``,
    ``BUILD_RESULT``, ``VALIDATION_RESULT``, ``TASK_STARTED``, the
    ``DECISION_*`` pair, ``ERROR_OBSERVED``, ``ERROR_RESOLVED``,
    ``LEARNING_CANDIDATE`` and ``USER_CORRECTION``, is deliberately NOT
    accepted in Phase 5 (S4, D3).
    """

    SESSION_STARTED = "SESSION_STARTED"
    TOOL_EXECUTED = "TOOL_EXECUTED"
    TOOL_FAILED = "TOOL_FAILED"
    FILE_CHANGED = "FILE_CHANGED"
    SESSION_COMPACTED = "SESSION_COMPACTED"
    SESSION_ENDED = "SESSION_ENDED"


class CaptureOutcome(StrEnum):
    """Observed tool outcome reported with a capture event."""

    OK = "OK"
    ERROR = "ERROR"
    CANCELLED = "CANCELLED"


__all__ = ["CaptureEventType", "CaptureOutcome"]
