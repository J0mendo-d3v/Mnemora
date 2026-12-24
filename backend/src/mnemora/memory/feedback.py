"""Deterministic outcome feedback weights, decay and reflection bounds (S10)."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Protocol

from mnemora.memory.entities import MemoryFeedback
from mnemora.memory.enums import FeedbackOutcome, SourceTrust
from mnemora.memory.validity import as_utc
from mnemora.proposals.models import MemoryProposal

SIGNAL_HALF_LIFE_DAYS = 30.0
SIGNAL_HALF_LIFE = timedelta(days=SIGNAL_HALF_LIFE_DAYS)
HUMAN_SIGNAL_WEIGHT = 2.0
AGENT_SIGNAL_WEIGHT = 1.0
UNTRUSTED_SIGNAL_WEIGHT = 0.0
FEEDBACK_RANK_CAP = 2.0
MIN_USEFUL_OUTCOMES = 2
MIN_USEFUL_WEIGHT = 1.0
UNUSED_REVIEW_AFTER_DAYS = 90
UNUSED_REVIEW_AFTER = timedelta(days=UNUSED_REVIEW_AFTER_DAYS)
MAX_FEEDBACK_SCAN = 1000
MAX_FEEDBACK_CONTENT_CHARS = 2000
MAX_REFLECT_MEMORIES = 100
MAX_REFLECT_PROPOSALS = 20
REFLECT_ACTOR = "system:reflect"

_OUTCOME_WEIGHTS: dict[FeedbackOutcome, float] = {
    FeedbackOutcome.USEFUL: 1.0,
    FeedbackOutcome.DEAD_END: -1.0,
    FeedbackOutcome.CORRECTED: -1.0,
}


class FeedbackRow(Protocol):
    """Minimal stored feedback shape needed to weight one signal."""

    outcome: FeedbackOutcome
    source_trust: SourceTrust
    created_at: datetime


@dataclass(frozen=True)
class FeedbackResult:
    """Outcome of recording one feedback signal and any replacement proposal."""

    feedback: MemoryFeedback
    proposal: MemoryProposal | None = None
    replayed: bool = False


def _trust_weight(value: SourceTrust | str | None) -> float:
    if isinstance(value, SourceTrust):
        trust = value
    else:
        try:
            trust = SourceTrust(str(value))
        except (TypeError, ValueError):
            return UNTRUSTED_SIGNAL_WEIGHT
    if trust is SourceTrust.USER:
        return HUMAN_SIGNAL_WEIGHT
    if trust is SourceTrust.AGENT:
        return AGENT_SIGNAL_WEIGHT
    return UNTRUSTED_SIGNAL_WEIGHT


def feedback_signal_weight(
    outcome: FeedbackOutcome,
    source_trust: SourceTrust | str | None,
    *,
    age: timedelta,
) -> float:
    """Return one signal weight: halved every 30 days, human above agent."""
    seconds = max(0.0, age.total_seconds())
    half_lives = seconds / SIGNAL_HALF_LIFE.total_seconds()
    return _OUTCOME_WEIGHTS[outcome] * _trust_weight(source_trust) * float(0.5**half_lives)


def feedback_row_weight(row: FeedbackRow, now: datetime) -> float:
    """Weight one stored feedback row relative to ``now``."""
    return feedback_signal_weight(
        row.outcome,
        row.source_trust,
        age=as_utc(now) - as_utc(row.created_at),
    )


def weighted_feedback(rows: Iterable[FeedbackRow], now: datetime) -> float:
    """Return the sum of every decayed, trust-weighted feedback signal."""
    return sum(feedback_row_weight(row, now) for row in rows)


def feedback_rank_adjustment(rows: Sequence[FeedbackRow], now: datetime) -> float:
    """Return the bounded ranking adjustment for one memory (S10)."""
    raw = weighted_feedback(rows, now)
    return max(-FEEDBACK_RANK_CAP, min(FEEDBACK_RANK_CAP, raw))


__all__ = [
    "AGENT_SIGNAL_WEIGHT",
    "FEEDBACK_RANK_CAP",
    "HUMAN_SIGNAL_WEIGHT",
    "MAX_FEEDBACK_CONTENT_CHARS",
    "MAX_FEEDBACK_SCAN",
    "MAX_REFLECT_MEMORIES",
    "MAX_REFLECT_PROPOSALS",
    "MIN_USEFUL_OUTCOMES",
    "MIN_USEFUL_WEIGHT",
    "REFLECT_ACTOR",
    "SIGNAL_HALF_LIFE",
    "SIGNAL_HALF_LIFE_DAYS",
    "UNTRUSTED_SIGNAL_WEIGHT",
    "UNUSED_REVIEW_AFTER",
    "UNUSED_REVIEW_AFTER_DAYS",
    "FeedbackResult",
    "FeedbackRow",
    "feedback_rank_adjustment",
    "feedback_row_weight",
    "feedback_signal_weight",
    "weighted_feedback",
]
