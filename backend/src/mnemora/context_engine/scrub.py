"""Deterministic redaction of credential-like spans in context item text (S8, S11).

The rule catalog is generated once for every consumer from
`contracts/secret-rules.json`; multi-line private-key blocks are processed before
single-line patterns so a block counts as one redaction.
"""

from __future__ import annotations

from dataclasses import dataclass

from mnemora.security.scanning import redact_secret_spans
from mnemora.security.secret_rules_generated import (
    BLOCK_SECRET_PATTERNS,
    SECRET_PATTERNS,
    SINGLE_LINE_SECRET_PATTERNS,
)

REDACTION_MARKER = "[REDACTED]"
PEM_BLOCK_PATTERN = BLOCK_SECRET_PATTERNS[0]


@dataclass(frozen=True, slots=True)
class ScrubResult:
    """Text after redaction plus how many spans were replaced."""

    text: str
    redactions: int


def scrub_text(text: str) -> ScrubResult:
    """Replace every credential-like span with the redaction marker."""
    text_out, redactions = redact_secret_spans(text, SECRET_PATTERNS, REDACTION_MARKER)
    return ScrubResult(text=text_out, redactions=redactions)


__all__ = [
    "BLOCK_SECRET_PATTERNS",
    "PEM_BLOCK_PATTERN",
    "REDACTION_MARKER",
    "SECRET_PATTERNS",
    "SINGLE_LINE_SECRET_PATTERNS",
    "ScrubResult",
    "scrub_text",
]
