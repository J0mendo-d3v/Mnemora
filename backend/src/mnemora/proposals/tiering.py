"""Deterministic, server-side proposal tier classifier (S16).

The classifier is a pure function: it reads a proposal's operations plus the
server-assigned source trust and origin of every piece of evidence attached to
the referenced memories. It returns Tier 2 only for the low-risk class in S16
and fails closed to Tier 3 for anything unknown, missing, untrusted or
protected.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass

import structlog

from mnemora.memory.enums import MemoryKind, SourceTrust
from mnemora.proposals.enums import ProposalTier

logger = structlog.get_logger("mnemora.proposals.tiering")

TIER2_OPERATIONS: frozenset[str] = frozenset({"reinforce"})
TRUSTED_SOURCE_TRUSTS: frozenset[SourceTrust] = frozenset({SourceTrust.USER, SourceTrust.AGENT})
MULTI_ORIGIN_KINDS: frozenset[MemoryKind] = frozenset({MemoryKind.DECISION, MemoryKind.PREFERENCE})


@dataclass(frozen=True)
class TierEvidence:
    """Server-assigned trust and origin of one stored evidence row."""

    memory_id: str
    source_trust: SourceTrust | str | None
    origin: str | None = None


@dataclass(frozen=True)
class TierMemory:
    """Server facts about one memory referenced by a proposal operation."""

    memory_id: str
    kind: MemoryKind | str | None
    source_trust: SourceTrust | str | None = None


def classify_proposal_tier(
    operations: Sequence[object],
    *,
    evidence: Sequence[TierEvidence],
    memories: Mapping[str, TierMemory] | Sequence[TierMemory],
) -> ProposalTier:
    """Return Tier 2 only when every S16 condition holds; otherwise Tier 3."""
    try:
        return _classify(operations, evidence=evidence, memories=memories)
    except Exception as exc:
        logger.warning(
            "proposal.tier_classification_failed",
            error_type=type(exc).__name__,
        )
        return ProposalTier.TIER_3


def _operation_name(operation: object) -> object:
    if isinstance(operation, Mapping):
        return operation.get("op")
    return getattr(operation, "op", None)


def _operation_memory_id(operation: object) -> object:
    if isinstance(operation, Mapping):
        return operation.get("memory_id")
    return getattr(operation, "memory_id", None)


def _operation_confidence(operation: object) -> object:
    if isinstance(operation, Mapping):
        return operation.get("confidence")
    return getattr(operation, "confidence", None)


def _trusted(value: object) -> bool:
    try:
        trust = value if isinstance(value, SourceTrust) else SourceTrust(str(value))
    except (TypeError, ValueError):
        return False
    return trust in TRUSTED_SOURCE_TRUSTS


def _kind(value: object) -> MemoryKind | None:
    try:
        return value if isinstance(value, MemoryKind) else MemoryKind(str(value))
    except (TypeError, ValueError):
        return None


def _classify(
    operations: Sequence[object],
    *,
    evidence: Sequence[TierEvidence],
    memories: Mapping[str, TierMemory] | Sequence[TierMemory],
) -> ProposalTier:
    if not operations:
        return ProposalTier.TIER_3
    if isinstance(memories, Mapping):
        memory_map: dict[str, TierMemory] = {
            str(memory_id): memory for memory_id, memory in memories.items()
        }
    else:
        memory_map = {memory.memory_id: memory for memory in memories}

    targets: list[str] = []
    for operation in operations:
        name = _operation_name(operation)
        if not isinstance(name, str) or name not in TIER2_OPERATIONS:
            return ProposalTier.TIER_3
        if _operation_confidence(operation) is not None:
            # Tier 2 reinforce is confidence-neutral; a confidence change fails closed.
            return ProposalTier.TIER_3
        memory_id = _operation_memory_id(operation)
        if not isinstance(memory_id, str) or not memory_id:
            return ProposalTier.TIER_3
        memory = memory_map.get(memory_id)
        if memory is None:
            return ProposalTier.TIER_3
        if _kind(memory.kind) is None:
            return ProposalTier.TIER_3
        if not _trusted(memory.source_trust):
            return ProposalTier.TIER_3
        targets.append(memory_id)

    if not evidence:
        return ProposalTier.TIER_3
    evidence_by_memory: dict[str, list[TierEvidence]] = {}
    for row in evidence:
        if not isinstance(row, TierEvidence):
            return ProposalTier.TIER_3
        if not isinstance(row.memory_id, str) or not row.memory_id:
            return ProposalTier.TIER_3
        if not _trusted(row.source_trust):
            return ProposalTier.TIER_3
        evidence_by_memory.setdefault(row.memory_id, []).append(row)

    for memory_id in targets:
        rows = evidence_by_memory.get(memory_id)
        if not rows:
            return ProposalTier.TIER_3
        memory = memory_map[memory_id]
        kind = _kind(memory.kind)
        if kind in MULTI_ORIGIN_KINDS:
            origins = {row.origin for row in rows if isinstance(row.origin, str) and row.origin}
            if len(origins) < 2:
                return ProposalTier.TIER_3
    return ProposalTier.TIER_2
