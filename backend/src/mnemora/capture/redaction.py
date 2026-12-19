"""Deterministic redaction of credential-like spans in capture fields (S6, S7; D3).

The pattern tuples mirror ``mnemora.context_engine.scrub`` exactly. The capture
package may not import the context engine, so the list is duplicated here and a
parity test asserts both modules keep identical patterns and flags. Multi-line
private-key blocks are matched as one whole block and counted once.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass

REDACTION_MARKER = "[REDACTED]"

SINGLE_LINE_SECRET_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"\bsk-[A-Za-z0-9_-]{16,}"),
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}"),
    re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}"),
    re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}"),
    re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._~+/-]{16,}"),
    re.compile(r"(?i)\b(?:password|passwd|secret|api[_-]?key|access[_-]?token)\s*[:=]\s*\S{8,}"),
)

# Matches "BEGIN <label> PRIVATE KEY..." through the matching END marker;
# without an END marker the block is redacted until the end of the text.
PEM_BLOCK_PATTERN = re.compile(
    r"-----BEGIN (?P<label>[A-Z0-9 ]*PRIVATE KEY[A-Z ]*)-----"
    r"[\s\S]*?"
    r"(?:-----END (?P=label)-----|\Z)"
)

BLOCK_SECRET_PATTERNS: tuple[re.Pattern[str], ...] = (PEM_BLOCK_PATTERN,)

SECRET_PATTERNS: tuple[re.Pattern[str], ...] = BLOCK_SECRET_PATTERNS + SINGLE_LINE_SECRET_PATTERNS


@dataclass(frozen=True, slots=True)
class RedactionResult:
    """Text after redaction plus how many spans were replaced."""

    text: str
    redactions: int


def contains_secret_like(text: str) -> bool:
    """Return True when the text matches any credential redaction pattern."""
    return any(pattern.search(text) for pattern in SECRET_PATTERNS)


def redact_text(text: str) -> RedactionResult:
    """Replace every credential-like span with the redaction marker."""
    redacted = text
    redactions = 0
    for pattern in SECRET_PATTERNS:
        redacted, replaced = pattern.subn(REDACTION_MARKER, redacted)
        redactions += replaced
    return RedactionResult(text=redacted, redactions=redactions)


def sanitize_path_ref(path: str) -> str:
    """Normalize Windows separators to POSIX form before validation."""
    return path.replace("\\", "/")


def redact_path_ref(path: str) -> RedactionResult:
    """Sanitize and redact one relative path reference."""
    return redact_text(sanitize_path_ref(path))


def redact_counts(counts: Mapping[str, int]) -> tuple[dict[str, int], int]:
    """Redact count keys in sorted order, summing values that collapse."""
    redacted: dict[str, int] = {}
    redactions = 0
    for key in sorted(counts):
        result = redact_text(key)
        redactions += result.redactions
        redacted[result.text] = redacted.get(result.text, 0) + counts[key]
    return redacted, redactions


__all__ = [
    "BLOCK_SECRET_PATTERNS",
    "PEM_BLOCK_PATTERN",
    "REDACTION_MARKER",
    "SECRET_PATTERNS",
    "SINGLE_LINE_SECRET_PATTERNS",
    "RedactionResult",
    "contains_secret_like",
    "redact_counts",
    "redact_path_ref",
    "redact_text",
    "sanitize_path_ref",
]
