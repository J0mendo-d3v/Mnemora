"""Deterministic secret detection applied before any memory write (spec 19.1, S8)."""

import re
from collections.abc import Iterable

from mnemora.memory.errors import SecretContentError
from mnemora.security.scanning import contains_secret_pattern
from mnemora.security.secret_rules_generated import SECRET_PATTERNS

_SECRET_PATTERNS: tuple[re.Pattern[str], ...] = SECRET_PATTERNS


def contains_secret_like(text: str) -> bool:
    """Return True when the text matches any known secret pattern."""
    return contains_secret_pattern(text, _SECRET_PATTERNS)


def ensure_no_secrets(values: Iterable[str | None]) -> None:
    """Raise `SecretContentError` if any provided value looks like a secret."""
    for value in values:
        if value and contains_secret_like(value):
            raise SecretContentError("content looks like a secret and cannot be ingested")
