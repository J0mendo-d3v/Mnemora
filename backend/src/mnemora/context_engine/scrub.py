"""Deterministic redaction of credential-like spans in context item text (S8, S11).

The single-line pattern list mirrors `mnemora.ingestion.sanitization` exactly
minus its header-only private-key pattern; the context engine may not import
ingestion (D2), so the list is duplicated here and a test asserts both tuples
stay identical. Multi-line private-key blocks are matched as one whole block
(BEGIN marker through the matching END marker, or to the end of the text when
the END marker is missing) and counted as one redaction each.
"""

from __future__ import annotations

import re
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

# Matches "BEGIN <label> PRIVATE KEY..." through the matching END marker; the
# label group also covers "PGP PRIVATE KEY BLOCK" style blocks. Without an END
# marker the block is redacted until the end of the text.
PEM_BLOCK_PATTERN = re.compile(
    r"-----BEGIN (?P<label>[A-Z0-9 ]*PRIVATE KEY[A-Z ]*)-----"
    r"[\s\S]*?"
    r"(?:-----END (?P=label)-----|\Z)"
)

BLOCK_SECRET_PATTERNS: tuple[re.Pattern[str], ...] = (PEM_BLOCK_PATTERN,)

# Full processing order: whole blocks first so a block counts as one redaction,
# then the single-line patterns over whatever text remains.
SECRET_PATTERNS: tuple[re.Pattern[str], ...] = BLOCK_SECRET_PATTERNS + SINGLE_LINE_SECRET_PATTERNS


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


__all__ = [
    "BLOCK_SECRET_PATTERNS",
    "PEM_BLOCK_PATTERN",
    "REDACTION_MARKER",
    "SECRET_PATTERNS",
    "SINGLE_LINE_SECRET_PATTERNS",
    "ScrubResult",
    "scrub_text",
]
