"""Deterministic secret detection applied before any memory write (spec 19.1, S8)."""

import re
from collections.abc import Iterable

from mnemora.memory.errors import SecretContentError

_SECRET_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"\bsk-[A-Za-z0-9_-]{16,}"),
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}"),
    re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}"),
    re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}"),
    re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._~+/-]{16,}"),
    re.compile(
        r"(?i)\b(?:password|passwd|secret|api[_-]?key|access[_-]?token)\s*[:=]\s*\S{8,}"
    ),
)


def contains_secret_like(text: str) -> bool:
    """Return True when the text matches any known secret pattern."""
    return any(pattern.search(text) for pattern in _SECRET_PATTERNS)


def ensure_no_secrets(values: Iterable[str | None]) -> None:
    """Raise `SecretContentError` if any provided value looks like a secret."""
    for value in values:
        if value and contains_secret_like(value):
            raise SecretContentError("content looks like a secret and cannot be ingested")
