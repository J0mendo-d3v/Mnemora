"""Deterministic content normalization and hashing (spec 7.5, decision D3)."""

import hashlib
import re
import unicodedata

_WHITESPACE = re.compile(r"\s+")


def normalize_content(content: str) -> str:
    """NFKC-normalize, casefold and collapse whitespace to single spaces."""
    folded = unicodedata.normalize("NFKC", content).casefold()
    return _WHITESPACE.sub(" ", folded).strip()


def content_hash(content: str) -> str:
    """SHA-256 hex digest of the normalized content."""
    return hashlib.sha256(normalize_content(content).encode("utf-8")).hexdigest()
