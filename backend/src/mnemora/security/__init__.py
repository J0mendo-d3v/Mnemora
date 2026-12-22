"""Deterministic secret catalog shared across backend contexts (S6)."""

from mnemora.security.scanning import (
    contains_secret_pattern,
    normalize_for_scan,
    redact_secret_spans,
)
from mnemora.security.secret_rules_generated import (
    BLOCK_SECRET_PATTERNS,
    SECRET_PATTERNS,
    SINGLE_LINE_SECRET_PATTERNS,
)

__all__ = [
    "BLOCK_SECRET_PATTERNS",
    "SECRET_PATTERNS",
    "SINGLE_LINE_SECRET_PATTERNS",
    "contains_secret_pattern",
    "normalize_for_scan",
    "redact_secret_spans",
]
