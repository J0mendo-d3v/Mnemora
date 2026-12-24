"""Deterministic near-duplicate and conflict relation proposals (S7)."""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Container, Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime
from difflib import SequenceMatcher
from typing import Literal, Protocol

from mnemora.memory.enums import MemoryKind, MemoryType
from mnemora.memory.redaction import REDACTED_MARKER
from mnemora.proposals.models import (
    MergeOperation,
    MergeSource,
    ProposalOperation,
    SupersedeOperation,
)
from mnemora.retrieval.stopwords import STOP_WORDS
from mnemora.security import SECRET_PATTERNS, redact_secret_spans

NEAR_DUPLICATE_THRESHOLD = 0.55
MIN_NORMALIZED_LENGTH = 12
MIN_UNIQUE_TRIGRAMS = 4
MIN_UNIQUE_TRIGRAM_RATIO = 0.5
MAX_RELATION_MEMORIES = 100
MAX_RELATION_PROPOSALS = 20
MAX_SEMANTIC_RELATION_NEIGHBORS = 5
MAX_SUMMARY_SNIPPET = 120
RELATION_DETECTOR_ACTOR = "system:relations"

RelationSuggestion = Literal["same", "replaces"]
RelationPairKey = tuple[str, str, str, str]

_NUMBER_RE = re.compile(r"^\d+(?:[.,]\d+)*$")
_TOKEN_RE = re.compile(r"[^\W_]+", re.UNICODE)
_NEGATIONS = frozenset(
    {
        "no",
        "not",
        "never",
        "nunca",
        "jamas",
        "sin",
        "without",
        "ni",
        "nor",
        "tampoco",
        "ningun",
        "ninguna",
        "ninguno",
        "nadie",
        "nothing",
    }
)
_NUMBER_WORDS = frozenset(
    {
        "cero",
        "uno",
        "dos",
        "tres",
        "cuatro",
        "cinco",
        "seis",
        "siete",
        "ocho",
        "nueve",
        "diez",
        "once",
        "doce",
        "zero",
        "one",
        "two",
        "three",
        "four",
        "five",
        "six",
        "seven",
        "eight",
        "nine",
        "ten",
        "eleven",
        "twelve",
    }
)


class RelationSemanticCandidates(Protocol):
    """Optional semantic candidate lookup over active embeddings (S7)."""

    def candidate_memory_ids(
        self,
        *,
        tenant_id: str,
        project_id: str,
        text: str,
        limit: int,
    ) -> Sequence[str]: ...


@dataclass(frozen=True)
class RelationMemory:
    """One current memory read by relation detection."""

    memory_id: str
    version_id: str
    content: str
    memory_type: MemoryType
    kind: MemoryKind
    topic_key: str | None
    created_at: datetime
    valid_from: datetime | None


@dataclass(frozen=True)
class RelationCandidate:
    """A detected possible relation between two current memories."""

    older: RelationMemory
    newer: RelationMemory
    similarity: float | None
    triggers: tuple[str, ...]
    same_topic_key: bool
    semantic: bool
    suggestion: RelationSuggestion


@dataclass(frozen=True)
class _Token:
    raw: str
    norm: str
    index: int


def _strip_accents(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch))


def normalize_relation_text(text: str) -> str:
    """Return lowercase ASCII text without accents or punctuation."""
    folded = _strip_accents(text).casefold()
    spaced = "".join(ch if ch.isalnum() else " " for ch in folded)
    return " ".join(spaced.split())


def _trigram_set(text: str) -> set[str] | None:
    normalized = normalize_relation_text(text)
    if len(normalized) < MIN_NORMALIZED_LENGTH:
        return None
    windows = [normalized[index : index + 3] for index in range(len(normalized) - 2)]
    unique = set(windows)
    if len(unique) < MIN_UNIQUE_TRIGRAMS:
        return None
    if len(unique) / len(windows) < MIN_UNIQUE_TRIGRAM_RATIO:
        return None
    return unique


def trigram_similarity(first: str, second: str) -> float | None:
    """Return trigram Jaccard similarity, or None for discarded texts."""
    first_trigrams = _trigram_set(first)
    second_trigrams = _trigram_set(second)
    if first_trigrams is None or second_trigrams is None:
        return None
    union = first_trigrams | second_trigrams
    if not union:
        return None
    return len(first_trigrams & second_trigrams) / len(union)


def is_near_duplicate(first: str, second: str) -> bool:
    """Return True when both texts are usable and similarity reaches 0.55."""
    similarity = trigram_similarity(first, second)
    return similarity is not None and similarity >= NEAR_DUPLICATE_THRESHOLD


def _tokens(text: str) -> list[_Token]:
    tokens: list[_Token] = []
    for index, match in enumerate(_TOKEN_RE.finditer(text)):
        raw = match.group(0)
        tokens.append(_Token(raw=raw, norm=_strip_accents(raw).casefold(), index=index))
    return tokens


def _is_name(token: _Token) -> bool:
    if token.norm in STOP_WORDS:
        return False
    if not any(ch.isupper() for ch in token.raw):
        return False
    uppercase = sum(1 for ch in token.raw if ch.isupper())
    return uppercase >= 2 or token.index > 0


def _is_changeable(token: _Token) -> bool:
    if token.norm in _NEGATIONS or token.norm in _NUMBER_WORDS:
        return True
    if _NUMBER_RE.match(token.norm):
        return True
    return _is_name(token)


def suggest_relation(first: str, second: str) -> RelationSuggestion:
    """Suggest 'replaces' when only numbers, names or negations changed."""
    first_tokens = _tokens(first)
    second_tokens = _tokens(second)
    first_norms = [token.norm for token in first_tokens]
    second_norms = [token.norm for token in second_tokens]
    if first_norms == second_norms:
        return "same"
    matcher = SequenceMatcher(None, first_norms, second_norms, autojunk=False)
    changed = False
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            continue
        changed = True
        touched = [*first_tokens[i1:i2], *second_tokens[j1:j2]]
        if not touched or not all(_is_changeable(token) for token in touched):
            return "same"
    return "replaces" if changed else "same"


def pair_key(
    first_memory_id: str,
    first_version_id: str,
    second_memory_id: str,
    second_version_id: str,
) -> RelationPairKey:
    """Return an order-independent key for one compared memory pair."""
    first = (first_memory_id, first_version_id)
    second = (second_memory_id, second_version_id)
    ordered = (first, second) if first <= second else (second, first)
    return (ordered[0][0], ordered[0][1], ordered[1][0], ordered[1][1])


def _id_pair(first: str, second: str) -> tuple[str, str]:
    return (first, second) if first <= second else (second, first)


def _clip_snippet(text: str) -> str:
    redacted = redact_relation_text(text)
    collapsed = " ".join(redacted.split())
    if len(collapsed) <= MAX_SUMMARY_SNIPPET:
        return collapsed
    return collapsed[: MAX_SUMMARY_SNIPPET - 3] + "..."


def redact_relation_text(text: str) -> str:
    """Redact credential-like spans from detection-generated free text."""
    redacted, _ = redact_secret_spans(text, SECRET_PATTERNS, REDACTED_MARKER)
    return redacted


def _similarity_text(similarity: float | None) -> str:
    return "n/a" if similarity is None else f"{similarity:.2f}"


def relation_summary(candidate: RelationCandidate) -> str:
    """Build the human-readable relation question shown in proposals list/show."""
    return (
        "Possible relation (same, replaces, or different): "
        f"{candidate.older.memory_id} and {candidate.newer.memory_id}; "
        f"suggested: {candidate.suggestion}; "
        f"similarity: {_similarity_text(candidate.similarity)}; "
        f"same_topic_key={str(candidate.same_topic_key).lower()}; "
        f"semantic={str(candidate.semantic).lower()}; "
        f"triggers={','.join(candidate.triggers)}; "
        f"older: {_clip_snippet(candidate.older.content)} | "
        f"newer: {_clip_snippet(candidate.newer.content)}"
    )


def relation_reason(candidate: RelationCandidate) -> str:
    """Build the operation reason naming the question and suggested relation."""
    return (
        "possible relation (same, replaces, or different); "
        f"suggested: {candidate.suggestion}; "
        f"similarity={_similarity_text(candidate.similarity)}; "
        f"same_topic_key={str(candidate.same_topic_key).lower()}; "
        f"semantic={str(candidate.semantic).lower()}; "
        f"triggers={','.join(candidate.triggers)}"
    )


def build_relation_operation(candidate: RelationCandidate, *, since: datetime) -> ProposalOperation:
    """Translate one confirmed relation proposal into an existing operation."""
    reason = relation_reason(candidate)
    if candidate.suggestion == "replaces":
        return SupersedeOperation(
            op="supersede",
            memory_id=candidate.older.memory_id,
            version_id=candidate.older.version_id,
            content=redact_relation_text(candidate.newer.content),
            memory_type=candidate.newer.memory_type,
            kind=candidate.newer.kind,
            since=since,
            reason=reason,
            replacement_memory_id=candidate.newer.memory_id,
            replacement_version_id=candidate.newer.version_id,
        )
    return MergeOperation(
        op="merge",
        memory_id=candidate.newer.memory_id,
        version_id=candidate.newer.version_id,
        sources=(
            MergeSource(
                memory_id=candidate.older.memory_id,
                version_id=candidate.older.version_id,
            ),
        ),
        reason=reason,
    )


def relation_candidate(
    older: RelationMemory,
    newer: RelationMemory,
    *,
    semantic: bool = False,
    excluded_keys: Container[RelationPairKey] = frozenset(),
) -> RelationCandidate | None:
    """Return the relation candidate for one ordered pair, or None without triggers."""
    if older.memory_id == newer.memory_id:
        return None
    if older.memory_type is not newer.memory_type:
        return None
    similarity = trigram_similarity(older.content, newer.content)
    same_topic_key = older.topic_key is not None and older.topic_key == newer.topic_key
    triggers: list[str] = []
    if similarity is not None and similarity >= NEAR_DUPLICATE_THRESHOLD:
        triggers.append("near_duplicate")
    if same_topic_key:
        triggers.append("same_topic_key")
    if semantic:
        triggers.append("semantic")
    if not triggers:
        return None
    key = pair_key(
        older.memory_id,
        older.version_id,
        newer.memory_id,
        newer.version_id,
    )
    if key in excluded_keys:
        return None
    return RelationCandidate(
        older=older,
        newer=newer,
        similarity=similarity,
        triggers=tuple(triggers),
        same_topic_key=same_topic_key,
        semantic=semantic,
        suggestion=suggest_relation(older.content, newer.content),
    )


def find_relation_candidates(
    memories: Sequence[RelationMemory],
    *,
    semantic_pairs: Iterable[tuple[str, str]] = (),
    excluded_keys: Container[RelationPairKey] = frozenset(),
    max_proposals: int = MAX_RELATION_PROPOSALS,
) -> list[RelationCandidate]:
    """Return bounded, deterministic relation candidates for one detection run."""
    ordered = sorted(memories, key=lambda memory: (memory.created_at, memory.memory_id))
    semantic_ids = {_id_pair(first, second) for first, second in semantic_pairs}
    candidates: list[RelationCandidate] = []
    for first_index, older in enumerate(ordered):
        for newer in ordered[first_index + 1 :]:
            candidate = relation_candidate(
                older,
                newer,
                semantic=_id_pair(older.memory_id, newer.memory_id) in semantic_ids,
                excluded_keys=excluded_keys,
            )
            if candidate is not None:
                candidates.append(candidate)
    candidates.sort(
        key=lambda candidate: (
            -(candidate.similarity if candidate.similarity is not None else 0.0),
            candidate.older.memory_id,
            candidate.newer.memory_id,
        )
    )
    return candidates[: max(0, max_proposals)]
