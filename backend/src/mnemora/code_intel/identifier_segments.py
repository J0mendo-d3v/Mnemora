"""Deterministic identifier segmentation for symbol search (S3, C2).

Splits source identifiers into lower-cased search segments on camelCase,
PascalCase, snake_case, kebab-case, acronym runs and digit boundaries so that
`SpendReporter`, `spend_reporter` and `spend reporter` all share the same
segment sequence. The output is bounded per token and per symbol so a hostile
or generated name cannot grow the segment index without limit.
"""

from __future__ import annotations

import re
from collections.abc import Sequence

MAX_SEGMENTS_PER_SYMBOL = 32
MAX_SEGMENT_CHARS = 64
_SEGMENT_RE = re.compile(r"[A-Z]+(?=[A-Z][a-z])|[A-Z]?[a-z]+|[0-9]+|[A-Z]+")


def identifier_segments(
    value: str,
    *,
    max_segments: int = MAX_SEGMENTS_PER_SYMBOL,
) -> tuple[str, ...]:
    """Split `value` into lower-cased bounded segments, deterministically.

    Non-alphanumeric separators (`_`, `-`, spaces, dots, slashes and other
    punctuation) delimit tokens; tokens inside an identifier follow the
    acronym/camel/digit boundaries. Each segment is truncated to
    `MAX_SEGMENT_CHARS` and the sequence stops at `max_segments`.
    """
    if max_segments <= 0:
        return ()
    segments: list[str] = []
    for match in _SEGMENT_RE.finditer(value):
        segment = match.group(0).lower()[:MAX_SEGMENT_CHARS]
        if not segment:
            continue
        segments.append(segment)
        if len(segments) >= max_segments:
            break
    return tuple(segments)


def symbol_segment_terms(
    name: str,
    qualified_name: str,
    *,
    max_segments: int = MAX_SEGMENTS_PER_SYMBOL,
) -> tuple[str, ...]:
    """Return the bounded unique segment terms indexed for one symbol.

    The symbol name segments come first so a tight bound always keeps the name
    searchable; qualified-name segments follow when not already present.
    """
    if max_segments <= 0:
        return ()
    terms: list[str] = []
    seen: set[str] = set()
    for source in (name, qualified_name):
        for segment in identifier_segments(source, max_segments=max_segments):
            if segment in seen:
                continue
            seen.add(segment)
            terms.append(segment)
            if len(terms) >= max_segments:
                return tuple(terms)
    return tuple(terms)


def symbol_segment_text(
    name: str,
    qualified_name: str,
    *,
    max_segments: int = MAX_SEGMENTS_PER_SYMBOL,
) -> str:
    """Return the space-joined segment text stored in the segment FTS index."""
    return segment_text(symbol_segment_terms(name, qualified_name, max_segments=max_segments))


def segment_text(segments: Sequence[str]) -> str:
    """Join already-normalized segments into one FTS-indexed string."""
    return " ".join(segments)
