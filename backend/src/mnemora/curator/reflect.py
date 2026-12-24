"""Deterministic reflection rules for confidence and unused-memory review (S10)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime

from mnemora.memory.entities import MemoryFeedback, MemoryItem
from mnemora.memory.enums import Confidence, FeedbackOutcome
from mnemora.memory.feedback import (
    MIN_USEFUL_OUTCOMES,
    MIN_USEFUL_WEIGHT,
    UNUSED_REVIEW_AFTER,
    UNUSED_REVIEW_AFTER_DAYS,
    weighted_feedback,
)
from mnemora.memory.validity import as_utc
from mnemora.proposals.enums import ProposalOrigin, ProposalStatus
from mnemora.proposals.models import (
    DeprecateOperation,
    MemoryProposal,
    ProposalOperation,
    ReinforceOperation,
)

_NEXT_CONFIDENCE: dict[Confidence, Confidence] = {
    Confidence.LOW: Confidence.MEDIUM,
    Confidence.MEDIUM: Confidence.HIGH,
}
UNUSED_REASON = f"unused for at least {UNUSED_REVIEW_AFTER_DAYS} days; review before deprecating"


def confidence_proposal(
    item: MemoryItem,
    rows: Sequence[MemoryFeedback],
    now: datetime,
) -> tuple[ReinforceOperation, str] | None:
    """Raise confidence by one level after enough decayed useful outcomes."""
    target = _NEXT_CONFIDENCE.get(item.confidence)
    if target is None or item.current_version_id is None:
        return None
    useful = [row for row in rows if row.outcome is FeedbackOutcome.USEFUL]
    if len(useful) < MIN_USEFUL_OUTCOMES:
        return None
    useful_weight = weighted_feedback(useful, now)
    if useful_weight < MIN_USEFUL_WEIGHT:
        return None
    if weighted_feedback(rows, now) <= 0:
        return None
    operation = ReinforceOperation(
        op="reinforce",
        memory_id=item.id,
        version_id=item.current_version_id,
        reason=(
            f"{len(useful)} useful outcomes (weight {useful_weight:.2f}); "
            f"raise confidence from {item.confidence.value} to {target.value}"
        ),
        confidence=target,
    )
    summary = (
        f"Raise confidence for memory {item.id} from {item.confidence.value} "
        f"to {target.value} after {len(useful)} useful outcomes"
    )
    return operation, summary


def unused_proposal(
    item: MemoryItem,
    rows: Sequence[MemoryFeedback],
    now: datetime,
) -> tuple[DeprecateOperation, str] | None:
    """Propose reviewing a memory that has had no activity for months."""
    if item.current_version_id is None:
        return None
    activity = [as_utc(item.created_at), as_utc(item.updated_at)]
    activity.extend(as_utc(row.created_at) for row in rows)
    if as_utc(now) - max(activity) < UNUSED_REVIEW_AFTER:
        return None
    operation = DeprecateOperation(
        op="deprecate",
        memory_id=item.id,
        version_id=item.current_version_id,
        reason=UNUSED_REASON,
    )
    summary = (
        f"Review unused memory {item.id}: no activity for at least {UNUSED_REVIEW_AFTER_DAYS} days"
    )
    return operation, summary


def reflect_operation_key(operation: ProposalOperation) -> tuple[str, ...] | None:
    """Return the deduplication key for one reflection-generated operation."""
    if isinstance(operation, ReinforceOperation) and operation.confidence is not None:
        return (
            "confidence",
            operation.memory_id,
            operation.version_id,
            operation.confidence.value,
        )
    if isinstance(operation, DeprecateOperation):
        return ("unused", operation.memory_id, operation.version_id)
    return None


def existing_reflect_keys(proposals: Sequence[MemoryProposal]) -> set[tuple[str, ...]]:
    """Collect keys of already-drafted, still-open reflect proposals."""
    keys: set[tuple[str, ...]] = set()
    for proposal in proposals:
        if proposal.origin is not ProposalOrigin.REFLECT:
            continue
        if proposal.status is not ProposalStatus.PENDING:
            continue
        for operation in proposal.operations:
            key = reflect_operation_key(operation)
            if key is not None:
                keys.add(key)
    return keys


def group_feedback(rows: Sequence[MemoryFeedback]) -> Mapping[str, list[MemoryFeedback]]:
    """Group feedback rows by memory id."""
    grouped: dict[str, list[MemoryFeedback]] = {}
    for row in rows:
        grouped.setdefault(row.memory_id, []).append(row)
    return grouped


__all__ = [
    "UNUSED_REASON",
    "confidence_proposal",
    "existing_reflect_keys",
    "group_feedback",
    "reflect_operation_key",
    "unused_proposal",
]
