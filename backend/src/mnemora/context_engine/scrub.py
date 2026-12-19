"""Deterministic redaction of credential-like spans in context item text (S8, S11).

The pattern list mirrors `mnemora.ingestion.sanitization` exactly. The context
engine may not import ingestion (D2), so the list is duplicated here and a test
asserts both pattern tuples stay identical.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

REDACTION_MARKER = "[REDACTED]"

SECRET_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"\bsk-[A-Za-z0-9_-]{16,}"),
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}"),
    re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}"),
    re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}"),
    re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._~+/-]{16,}"),
    re.compile(r"(?i)\b(?:password|passwd|secret|api[_-]?key|access[_-]?token)\s*[:=]\s*\S{8,}"),
)


@dataclass(frozen=True, slots=True)
class ScrubResult:
    """Text after redaction plus how many spans were replaced."""

    text: str
    redactions: int


def scrub_text(text: str) -> ScrubResult:
    """Replace every credential-like span with the redaction marker."""
    redacted = text
    redactions = 0
    for pattern in SECRET_PATTERNS:
        redacted, replaced = pattern.subn(REDACTION_MARKER, redacted)
        redactions += replaced
    return ScrubResult(text=redacted, redactions=redactions)


__all__ = ["REDACTION_MARKER", "SECRET_PATTERNS", "ScrubResult", "scrub_text"]
