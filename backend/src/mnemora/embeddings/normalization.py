"""Text normalization for embedding input (spec 8.5, decision D3)."""

import unicodedata


def normalize_text(text: str) -> str:
    """Apply UNICODE NFKC and trim surrounding whitespace, with no prefixes.

    D3: the model card requires no query or document prefix, so both paths
    share this single normalization.
    """
    return unicodedata.normalize("NFKC", text).strip()
