"""Text normalization for embedding input (spec 8.5, decision D3)."""

import hashlib
import unicodedata


def normalize_text(text: str) -> str:
    """Apply UNICODE NFKC and trim surrounding whitespace, with no prefixes.

    D3: the model card requires no query or document prefix, so both paths
    share this single normalization.
    """
    return unicodedata.normalize("NFKC", text).strip()


def embedding_content_hash(text: str) -> str:
    """SHA-256 hex digest of the NFKC+trim text used as embedding input."""
    return hashlib.sha256(normalize_text(text).encode("utf-8")).hexdigest()
