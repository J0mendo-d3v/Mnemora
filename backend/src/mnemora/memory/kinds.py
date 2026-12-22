"""Memory kind suggestions and constraint scope terms (S4).

Keywords only suggest a kind; they never change the stored kind. Constraint
scope terms (`applies_to`) are validated here once and reused by every trust
boundary that accepts them.
"""

from __future__ import annotations

import json
import re
from collections.abc import Sequence

from mnemora.memory.enums import MemoryKind
from mnemora.security import SECRET_PATTERNS, contains_secret_pattern

CONSTRAINT_SUGGESTION_KEYWORDS: tuple[str, ...] = (
    "must",
    "never",
    "always",
    "debe",
    "nunca",
)
MAX_APPLIES_TO_ITEMS = 8
MAX_APPLIES_TO_TERM_CHARS = 64
_KEYWORD_PATTERNS = tuple(
    re.compile(rf"\b{re.escape(keyword)}\b") for keyword in CONSTRAINT_SUGGESTION_KEYWORDS
)


def suggest_memory_kind(text: str) -> MemoryKind | None:
    """Return a keyword-based kind suggestion without changing stored kinds."""
    lowered = text.casefold()
    if any(pattern.search(lowered) for pattern in _KEYWORD_PATTERNS):
        return MemoryKind.CONSTRAINT
    return None


def normalize_applies_to_terms(value: Sequence[str] | None) -> tuple[str, ...] | None:
    """Validate and trim constraint scope terms, preserving their order."""
    if value is None:
        return None
    terms = list(value)
    if len(terms) > MAX_APPLIES_TO_ITEMS:
        raise ValueError(f"applies_to must have at most {MAX_APPLIES_TO_ITEMS} entries")
    normalized: list[str] = []
    for term in terms:
        if not isinstance(term, str):
            raise ValueError("applies_to entries must be strings")
        stripped = term.strip()
        if not stripped:
            raise ValueError("applies_to entries must not be blank")
        if len(stripped) > MAX_APPLIES_TO_TERM_CHARS:
            raise ValueError(
                f"applies_to entries must be at most {MAX_APPLIES_TO_TERM_CHARS} characters"
            )
        if "\x00" in stripped:
            raise ValueError("applies_to entries must not contain NUL bytes")
        if contains_secret_pattern(stripped, SECRET_PATTERNS):
            raise ValueError("applies_to entries must not contain credential-like content")
        if stripped not in normalized:
            normalized.append(stripped)
    return tuple(normalized)


def applies_to_to_json(value: tuple[str, ...] | None) -> str | None:
    """Serialize constraint scope terms for storage."""
    return None if value is None else json.dumps(list(value), ensure_ascii=False)


def applies_to_from_json(value: object) -> tuple[str, ...] | None:
    """Deserialize stored constraint scope terms."""
    if value is None:
        return None
    parsed = json.loads(str(value))
    if not isinstance(parsed, list) or not all(isinstance(item, str) for item in parsed):
        raise ValueError("stored applies_to must be a JSON array of strings")
    return tuple(parsed)


__all__ = [
    "CONSTRAINT_SUGGESTION_KEYWORDS",
    "MAX_APPLIES_TO_ITEMS",
    "MAX_APPLIES_TO_TERM_CHARS",
    "applies_to_from_json",
    "applies_to_to_json",
    "normalize_applies_to_terms",
    "suggest_memory_kind",
]
