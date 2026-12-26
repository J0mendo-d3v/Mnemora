"""Pure ranking rules for identifier-segment symbol search (S3, S10, C2).

Ranking tiers sit ahead of BM25:

1. exact qualified-name or exact name match;
2. exact segment-sequence match (camelCase, snake_case, kebab-case or words);
3. segment-aware prefix match (whole leading segments; a multi-segment query
   may finish with a partial final segment);
4. BM25 over the symbol's segment index (with the legacy FTS score as fallback
   for matches in signatures, docstrings and paths).

Generated, test and fixture paths carry a lower weight inside their tier but
are never filtered out; definition kinds rank above module/file-level symbols
within a tier, and ties break deterministically by qualified name and id.
"""

from __future__ import annotations

import re

from mnemora.code_intel.identifier_segments import (
    MAX_SEGMENTS_PER_SYMBOL,
    identifier_segments,
)

MAX_SEARCH_QUERY_CHARS = 256
MAX_QUERY_SEGMENTS = MAX_SEGMENTS_PER_SYMBOL
MAX_SEARCH_CANDIDATES = 500

TIER_EXACT = 4.0
TIER_SEGMENT_SEQUENCE = 3.0
TIER_PREFIX = 2.0
TIER_BM25 = 1.0

PATH_WEIGHT_NORMAL = 1.0
PATH_WEIGHT_LOWERED = 0.5

KIND_DEFINITION_BONUS = 100_000.0
_NON_DEFINITION_KINDS = frozenset({"module", "file", "project"})

_TEST_DIR_NAMES = frozenset({"test", "tests", "__tests__"})
_TEST_FILE_TOKENS = frozenset({"test", "tests", "spec"})
_FIXTURE_DIR_NAMES = frozenset({"fixture", "fixtures", "__fixtures__", "testdata"})
_FIXTURE_FILE_TOKENS = frozenset({"fixture", "fixtures"})
_GENERATED_DIR_NAMES = frozenset({"generated", "__generated__", "gen"})
_GENERATED_FILE_TOKENS = frozenset({"generated", "min"})


def query_segments(query: str) -> tuple[str, ...]:
    """Return the bounded segment sequence for one search query."""
    return identifier_segments(query, max_segments=MAX_QUERY_SEGMENTS)


def query_segment_match(segments: tuple[str, ...]) -> str:
    """Build a safe FTS5 AND query matching the leading segments exactly.

    Every query segment except the final one must match a whole indexed
    segment; only the final query segment may match a token prefix. This keeps
    a multi-word query from matching incidental longer tokens (for example
    `order test` must not match the module token `orders`), while a single
    segment still supports prefix matching.
    """
    terms = [segment for segment in segments if segment]
    if not terms:
        return ""
    escaped = [segment.replace(chr(34), chr(34) * 2) for segment in terms]
    if len(escaped) == 1:
        return f'"{escaped[0]}"'
    parts = [f'"{segment}"' for segment in escaped[:-1]]
    parts.append(f'"{escaped[-1]}"*')
    return " AND ".join(parts)


def path_weight(file_path: str) -> float:
    """Return the lower search weight for generated, test and fixture paths."""
    normalized = file_path.replace("\\", "/")
    parts = [part for part in normalized.split("/") if part]
    if not parts:
        return PATH_WEIGHT_NORMAL
    directories = [part.casefold() for part in parts[:-1]]
    filename = parts[-1].casefold()
    tokens = [token for token in re.split(r"[._-]+", filename) if token]
    if any(name in _TEST_DIR_NAMES for name in directories) or any(
        token in _TEST_FILE_TOKENS for token in tokens
    ):
        return PATH_WEIGHT_LOWERED
    if any(name in _FIXTURE_DIR_NAMES for name in directories) or any(
        token in _FIXTURE_FILE_TOKENS for token in tokens
    ):
        return PATH_WEIGHT_LOWERED
    if any(name in _GENERATED_DIR_NAMES for name in directories) or any(
        token in _GENERATED_FILE_TOKENS for token in tokens
    ):
        return PATH_WEIGHT_LOWERED
    return PATH_WEIGHT_NORMAL


def _segment_prefix_match(query_parts: tuple[str, ...], candidate_parts: tuple[str, ...]) -> bool:
    """Return True when the query names a segment-sequence prefix.

    A complete segment prefix matches at any separator boundary. A partial
    final segment is accepted only for multi-segment queries, so a lowercase
    keyword-like token cannot trigger a partial match on a single-word symbol
    name (`const` does not prefix-match `constructor`).
    """
    if not query_parts or not candidate_parts:
        return False
    if candidate_parts[: len(query_parts)] == query_parts:
        return True
    if len(query_parts) < 2 or len(candidate_parts) < len(query_parts):
        return False
    if candidate_parts[: len(query_parts) - 1] != query_parts[:-1]:
        return False
    last_query = query_parts[-1]
    last_candidate = candidate_parts[len(query_parts) - 1]
    return last_candidate != last_query and last_candidate.startswith(last_query)


def search_tier(query: str, name: str, qualified_name: str) -> float:
    """Return the highest ranking tier one candidate qualifies for."""
    cleaned = query.strip().casefold()
    if cleaned and (cleaned == name.casefold() or cleaned == qualified_name.casefold()):
        return TIER_EXACT
    segments = query_segments(query)
    if segments:
        name_segments = identifier_segments(name)
        qualified_segments = identifier_segments(qualified_name)
        if segments in (name_segments, qualified_segments):
            return TIER_SEGMENT_SEQUENCE
        if _segment_prefix_match(segments, name_segments):
            return TIER_PREFIX
        if _segment_prefix_match(segments, qualified_segments):
            return TIER_PREFIX
    return TIER_BM25


def _normalized_bm25(raw: float) -> float:
    if raw <= 0:
        return 0.0
    return raw / (1.0 + raw)


def rank_score(
    *,
    query: str,
    name: str,
    qualified_name: str,
    file_path: str,
    kind: str = "function",
    segment_bm25: float = 0.0,
    legacy_bm25: float = 0.0,
) -> float:
    """Return the composite positive score used for ordering and tie-breaks.

    Each tier is one million points apart and a definition kind adds 100,000
    points over module/file-level symbols within a tier, so neither a
    path-weight difference (at most 500 points) nor a BM25 difference (at most
    500 points) can let a lower tier or a module symbol overtake a definition
    of the same name.
    """
    tier = search_tier(query, name, qualified_name)
    kind_bonus = 0.0 if kind in _NON_DEFINITION_KINDS else KIND_DEFINITION_BONUS
    raw = segment_bm25 if segment_bm25 > 0 else legacy_bm25
    return (
        tier * 1_000_000.0
        + kind_bonus
        + path_weight(file_path) * 1_000.0
        + _normalized_bm25(raw) * 500.0
    )
