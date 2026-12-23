"""Sectioning of fused candidates into S4 context sections (D3).

Sections are filled in this fixed order: CONSTRAINT, MEMORY, EVIDENCE,
CODE_SYMBOL, DECISION, UNCERTAIN_FACT. Only ACTIVE memories reach CONSTRAINT
and MEMORY; UNCERTAIN memories reach UNCERTAIN_FACT only when the request
filtered on UNCERTAIN, where the text is always labelled `UNCERTAIN: `.
DEPRECATED and DELETED memories and CANDIDATE memories never reach a section.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence

from mnemora.context_engine.enums import ContextItemKind
from mnemora.context_engine.models import Citation, ContextItem, Provenance, Span
from mnemora.context_engine.ports import (
    CodeSymbolCandidate,
    DecisionCandidate,
    MemoryCandidate,
    MemoryProvenance,
)
from mnemora.context_engine.rrf import FusedEntry
from mnemora.memory.enums import MemoryKind, MemoryState
from mnemora.memory.kinds import CONSTRAINT_SUGGESTION_KEYWORDS
from mnemora.memory.validity import as_utc

DEFAULT_CONSTRAINT_KEYWORDS: tuple[str, ...] = CONSTRAINT_SUGGESTION_KEYWORDS
STALE_MARKER = "[STALE]"
UNVERIFIED_MARKER = "[UNVERIFIED]"
UNCERTAIN_LABEL = "UNCERTAIN: "
DECISION_SEPARATOR = " -> "

SECTION_ORDER: tuple[ContextItemKind, ...] = (
    ContextItemKind.CONSTRAINT,
    ContextItemKind.MEMORY,
    ContextItemKind.EVIDENCE,
    ContextItemKind.CODE_SYMBOL,
    ContextItemKind.DECISION,
    ContextItemKind.UNCERTAIN_FACT,
)

MEMORY_SECTIONS: tuple[ContextItemKind, ...] = (
    ContextItemKind.CONSTRAINT,
    ContextItemKind.MEMORY,
    ContextItemKind.UNCERTAIN_FACT,
)


def matches_constraint_keywords(text: str, keywords: Sequence[str]) -> bool:
    """True when the text contains any constraint keyword as a whole word."""
    lowered = text.lower()
    for keyword in keywords:
        stripped = keyword.strip().lower()
        if stripped and re.search(rf"\b{re.escape(stripped)}\b", lowered):
            return True
    return False


def memory_kind_for(
    state: MemoryState,
    text: str,
    keywords: Sequence[str] = DEFAULT_CONSTRAINT_KEYWORDS,
    kind: MemoryKind = MemoryKind.FACT,
) -> ContextItemKind | None:
    """Map one memory state and kind to its section, or None when not packageable."""
    del text, keywords
    if state is MemoryState.UNCERTAIN:
        return ContextItemKind.UNCERTAIN_FACT
    if state is MemoryState.ACTIVE:
        if kind is MemoryKind.CONSTRAINT:
            return ContextItemKind.CONSTRAINT
        return ContextItemKind.MEMORY
    return None


def build_memory_item(
    kind: ContextItemKind,
    candidate: MemoryCandidate,
    entry: FusedEntry,
    provenance: MemoryProvenance | None,
) -> ContextItem:
    """Build one CONSTRAINT, MEMORY or UNCERTAIN_FACT item from a fused candidate."""
    resolved = provenance or MemoryProvenance(memory_id=candidate.memory_id)
    metadata = [f"[{candidate.scope.value}]"]
    if candidate.applies_to:
        metadata.append(f"[applies_to: {', '.join(candidate.applies_to)}]")
    if candidate.valid_from is not None:
        month = as_utc(candidate.valid_from).strftime("%Y-%m")
        metadata.append(f"[desde {month}]")
    text = " ".join([*metadata, candidate.text])
    if candidate.supersedes_text is not None:
        text = f"{text} (antes: {candidate.supersedes_text})"
    if kind is ContextItemKind.UNCERTAIN_FACT:
        text = f"{UNCERTAIN_LABEL}{text}"
    return ContextItem(
        kind=kind,
        text=text,
        score=entry.fused_score,
        channel_scores=dict(entry.channel_scores),
        provenance=Provenance(
            memory_id=candidate.memory_id,
            version_id=candidate.version_id,
            source_ids=resolved.source_ids,
            origin_keys=resolved.origin_keys,
            evidence_ids=resolved.evidence_ids,
            event_id=resolved.event_id,
        ),
        scope=candidate.scope,
        applies_to=candidate.applies_to,
    )


def build_evidence_items(
    memory_item: ContextItem, provenance: MemoryProvenance
) -> tuple[ContextItem, ...]:
    """Build one EVIDENCE item per provenance evidence row of a selected memory."""
    items: list[ContextItem] = []
    for record in provenance.evidence:
        items.append(
            ContextItem(
                kind=ContextItemKind.EVIDENCE,
                text=f"{record.evidence_type}: {record.reference}",
                score=memory_item.score,
                channel_scores={},
                provenance=Provenance(
                    source_ids=provenance.source_ids,
                    evidence_ids=(record.evidence_id,),
                    evidence_id=record.evidence_id,
                ),
                scope=memory_item.scope,
            )
        )
    return tuple(items)


def build_code_item(candidate: CodeSymbolCandidate, entry: FusedEntry) -> ContextItem:
    """Build one CODE_SYMBOL item carrying path, span, freshness and stale marker."""
    detail = candidate.signature or candidate.name
    text = (
        f"{candidate.qualified_name} ({candidate.language.value}) "
        f"{candidate.file_path}:{candidate.start_line}-{candidate.end_line} {detail}"
    )
    if candidate.stale:
        text = f"{STALE_MARKER} {text}"
    elif not candidate.verified:
        text = f"{UNVERIFIED_MARKER} {text}"
    return ContextItem(
        kind=ContextItemKind.CODE_SYMBOL,
        text=text,
        score=entry.fused_score,
        channel_scores=dict(entry.channel_scores),
        provenance=Provenance(
            code_symbol_id=candidate.symbol_id,
            path=candidate.file_path,
            span=Span(
                start_line=candidate.start_line,
                start_column=candidate.start_column,
                end_line=candidate.end_line,
                end_column=candidate.end_column,
            ),
            freshness=candidate.freshness,
            stale=candidate.stale,
        ),
    )


def build_decision_item(candidate: DecisionCandidate) -> ContextItem:
    """Build one DECISION item with verdict id in decision_id and event_id."""
    text = candidate.question
    if candidate.recommendation:
        text = f"{candidate.question}{DECISION_SEPARATOR}{candidate.recommendation}"
    return ContextItem(
        kind=ContextItemKind.DECISION,
        text=text,
        score=0.0,
        channel_scores={},
        provenance=Provenance(
            decision_id=candidate.verdict_id,
            event_id=candidate.verdict_id,
        ),
    )


def _citation_for(item: ContextItem) -> Citation:
    provenance = item.provenance
    if item.kind in MEMORY_SECTIONS:
        memory_id = provenance.memory_id or ""
        version_id = provenance.version_id
        citation_id = f"mem:{memory_id}@{version_id}" if version_id else f"mem:{memory_id}"
        return Citation(
            citation_id=citation_id,
            kind=item.kind,
            label=memory_id,
            locator=version_id,
        )
    if item.kind is ContextItemKind.EVIDENCE:
        evidence_id = provenance.evidence_id or (
            provenance.evidence_ids[0] if provenance.evidence_ids else ""
        )
        return Citation(citation_id=f"evi:{evidence_id}", kind=item.kind, label=evidence_id)
    if item.kind is ContextItemKind.CODE_SYMBOL:
        symbol_id = provenance.code_symbol_id or ""
        return Citation(
            citation_id=f"code:{symbol_id}",
            kind=item.kind,
            label=symbol_id,
            locator=provenance.path,
        )
    verdict_id = provenance.decision_id or provenance.event_id or ""
    return Citation(citation_id=f"dec:{verdict_id}", kind=item.kind, label=verdict_id)


def build_citations(
    items_by_section: Mapping[ContextItemKind, tuple[ContextItem, ...]],
) -> tuple[Citation, ...]:
    """Return one stable citation per packaged item in section order."""
    citations: list[Citation] = []
    for kind in SECTION_ORDER:
        for item in items_by_section.get(kind, ()):
            citations.append(_citation_for(item))
    return tuple(citations)


__all__ = [
    "DECISION_SEPARATOR",
    "DEFAULT_CONSTRAINT_KEYWORDS",
    "MEMORY_SECTIONS",
    "SECTION_ORDER",
    "STALE_MARKER",
    "UNCERTAIN_LABEL",
    "UNVERIFIED_MARKER",
    "build_citations",
    "build_code_item",
    "build_decision_item",
    "build_evidence_items",
    "build_memory_item",
    "matches_constraint_keywords",
    "memory_kind_for",
]
