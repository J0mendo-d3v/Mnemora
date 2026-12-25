"""Token estimation from character counts (W1, S2, S13).

Until a harness reports real usage per call, sizes are estimated from
characters with one documented ratio. Every response that carries estimated
figures labels them as an estimate; they are never presented as a measured
saving of tokens or of answer quality.
"""

from __future__ import annotations

CHARS_PER_TOKEN = 4
ESTIMATE_LABEL = "estimate"
ESTIMATE_METHOD = "characters_divided_by_ratio"


def estimate_tokens(characters: int) -> int:
    """Return the estimated token count for a text of `characters` characters.

    The estimate is the character count divided by `CHARS_PER_TOKEN`, rounded
    up so that any non-empty text costs at least one token. It is always an
    estimate, never a measurement.
    """
    if characters <= 0:
        return 0
    return (characters + CHARS_PER_TOKEN - 1) // CHARS_PER_TOKEN


__all__ = [
    "CHARS_PER_TOKEN",
    "ESTIMATE_LABEL",
    "ESTIMATE_METHOD",
    "estimate_tokens",
]
