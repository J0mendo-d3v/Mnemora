"""Closed, versioned registry of spending reason codes (W1, S2, S3).

A request to spend tokens declares a reason code from this closed list. An
unknown code is refused and the refusal is counted; the registry version is
stored with every summary so a reader knows which closed list applied.
"""

from __future__ import annotations

REASON_REGISTRY_VERSION = 1

REASON_CODES: tuple[str, ...] = (
    "session_start_index",
    "post_compaction_reshow",
    "first_turn_signal",
    "tool_search",
    "tool_guide",
    "tool_context",
    "curator_draft",
    "explicit_user_request",
)

_REASON_CODE_SET = frozenset(REASON_CODES)


def is_known_reason_code(value: str) -> bool:
    """Return whether `value` belongs to the closed reason-code registry."""
    return value in _REASON_CODE_SET


def require_reason_code(value: str) -> str:
    """Return `value` when it is a known code; raise ValueError otherwise."""
    if not is_known_reason_code(value):
        raise ValueError("unknown reason code")
    return value


__all__ = [
    "REASON_CODES",
    "REASON_REGISTRY_VERSION",
    "is_known_reason_code",
    "require_reason_code",
]
