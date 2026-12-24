"""User text sanitization for safe full-text queries (D7, S11)."""

from __future__ import annotations

import re
import unicodedata
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass

from mnemora.retrieval.models import MAX_SEARCH_QUERY_LENGTH
from mnemora.retrieval.stopwords import STOP_WORDS

_TOKEN = re.compile(r"[^\W_]+", re.UNICODE)


def sanitize_query(text: str) -> str:
    """Turn arbitrary user text into a quoted FTS5 AND query.

    Only alphanumeric tokens survive; each is wrapped as an FTS5 phrase so
    operators, quotes, parentheses and punctuation cannot raise syntax errors.
    This AND form is kept for symbol and code search.
    """
    normalized = unicodedata.normalize("NFC", text)
    return " ".join(f'"{token}"' for token in _TOKEN.findall(normalized))


@dataclass(frozen=True, slots=True)
class MemoryQuery:
    """Safe FTS5 expression plus coverage fields for memory ranking (S11)."""

    match: str
    terms: tuple[str, ...]
    phrase: str
    fallback_eligible: bool = False


def _fold(token: str) -> str:
    decomposed = unicodedata.normalize("NFKD", token.casefold())
    return "".join(char for char in decomposed if not unicodedata.combining(char))


def _expression(tokens: Sequence[str]) -> str:
    return " OR ".join(f'"{token}"' for token in tokens)


def _select_tokens(tokens: Sequence[str], *, max_length: int) -> list[str]:
    full = _expression(tokens)
    if len(full) <= max_length:
        return list(tokens)
    folded = [_fold(token) for token in tokens]
    counts = Counter(folded)
    unique: list[tuple[str, str, int]] = []
    seen: set[str] = set()
    for index, (token, key) in enumerate(zip(tokens, folded, strict=True)):
        if key in seen:
            continue
        seen.add(key)
        unique.append((token, key, index))
    ranked = sorted(
        unique,
        key=lambda item: (-len(item[0]), counts[item[1]], item[2]),
    )
    selected: list[str] = []
    for token, _, _ in ranked:
        candidate = [*selected, token]
        if selected and len(_expression(candidate)) > max_length:
            continue
        selected.append(token)
        if len(_expression(selected)) > max_length:
            break
    return selected


def build_memory_query(
    text: str,
    *,
    max_length: int = MAX_SEARCH_QUERY_LENGTH,
) -> MemoryQuery:
    """Build an OR FTS5 expression for memory search.

    Spanish and English stop words are dropped; when every token is a stop word
    the original tokens are kept so the expression is never empty. When the
    quoted expression would exceed ``max_length``, the full question is processed
    first and the most informative tokens (longer, rarer within the question)
    are kept in priority order before the cut.
    """
    normalized = unicodedata.normalize("NFC", text)
    raw_tokens = _TOKEN.findall(normalized)
    if not raw_tokens:
        return MemoryQuery(match="", terms=(), phrase="")
    meaningful = [token for token in raw_tokens if _fold(token) not in STOP_WORDS]
    tokens = meaningful or raw_tokens
    selected = _select_tokens(tokens, max_length=max_length)
    phrase = " ".join(raw_tokens) if len(raw_tokens) > 1 else ""
    return MemoryQuery(
        match=_expression(selected),
        terms=tuple(selected),
        phrase=phrase,
        fallback_eligible=bool(meaningful),
    )


def sanitize_query_any(text: str, *, max_length: int = MAX_SEARCH_QUERY_LENGTH) -> str:
    """Turn arbitrary user text into a quoted FTS5 OR query for memories."""
    return build_memory_query(text, max_length=max_length).match


def coverage_ranking(query: MemoryQuery, content_column: str) -> tuple[str, tuple[str, ...]]:
    """Return the parameterized coverage expression used as ranking tie-break.

    Coverage counts query terms present in the content plus one extra point for
    the exact query phrase. Adapters order by BM25 first, coverage second, then
    the existing stable id order.
    """
    parts: list[str] = []
    params: list[str] = []
    for term in query.terms:
        parts.append(f"(CASE WHEN instr(lower({content_column}), lower(?)) > 0 THEN 1 ELSE 0 END)")
        params.append(term)
    if not parts:
        return "0", ()
    expression = " + ".join(parts)
    if query.phrase:
        expression = (
            f"({expression}) + "
            f"(CASE WHEN instr(lower({content_column}), lower(?)) > 0 THEN 1 ELSE 0 END)"
        )
        params.append(query.phrase)
    return f"({expression})", tuple(params)


__all__ = [
    "MemoryQuery",
    "build_memory_query",
    "coverage_ranking",
    "sanitize_query",
    "sanitize_query_any",
]
