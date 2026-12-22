"""Deterministic redaction of credential-like spans in capture fields (S6, S7; D3).

All consumers share the generated rule catalog from `contracts/secret-rules.json`.
Multi-line private-key blocks are matched as one whole block and counted once.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from mnemora.security.scanning import contains_secret_pattern, redact_secret_spans
from mnemora.security.secret_rules_generated import (
    BLOCK_SECRET_PATTERNS,
    SECRET_PATTERNS,
    SINGLE_LINE_SECRET_PATTERNS,
)

REDACTION_MARKER = "[REDACTED]"
PEM_BLOCK_PATTERN = BLOCK_SECRET_PATTERNS[0]


@dataclass(frozen=True, slots=True)
class RedactionResult:
    """Text after redaction plus how many spans were replaced."""

    text: str
    redactions: int


def contains_secret_like(text: str) -> bool:
    """Return True when the text matches any credential redaction pattern."""
    return contains_secret_pattern(text, SECRET_PATTERNS)


def redact_text(text: str) -> RedactionResult:
    """Replace every credential-like span with the redaction marker."""
    text_out, redactions = redact_secret_spans(text, SECRET_PATTERNS, REDACTION_MARKER)
    return RedactionResult(text=text_out, redactions=redactions)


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
