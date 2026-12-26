"""Closed sets of the process auditor domain (S2, S9, S19)."""

from enum import StrEnum


class FindingSeverity(StrEnum):
    """Severity of one process finding (S19)."""

    BLOCKER = "blocker"
    MAJOR = "major"
    MINOR = "minor"


class FindingConfidence(StrEnum):
    """Closed confidence enum; numeric scores are never used (S2, S15)."""

    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"


class FindingClass(StrEnum):
    """Finding class; the first three are protected (S12, S19)."""

    SECURITY = "security"
    UNVERIFIED_CLAIM = "unverified_claim"
    PENDING_ITEM = "pending_item"
    PROCESS = "process"
    COVERAGE = "coverage"
    TRACEABILITY = "traceability"
    OTHER = "other"


class FindingStatus(StrEnum):
    """Lifecycle status of a finding (S19)."""

    OPEN = "open"
    ACKNOWLEDGED = "acknowledged"
    CORRECTED = "corrected"
    WAIVED = "waived"
    DISPROVEN = "disproven"
    EXPIRED = "expired"


class ActorKind(StrEnum):
    """Who set a lifecycle status.

    ``MODEL`` exists so the transition rules can reject it with a typed error;
    it is never stored in the append-only lifecycle events table.
    """

    ORCHESTRATOR = "orchestrator"
    CHECK = "check"
    PERSON = "person"
    MODEL = "model"


class PendingSource(StrEnum):
    """Origin of one pending register item (S9)."""

    ADVISORY = "advisory"
    DEFERRED_HARDENING = "deferred_hardening"
    UNAPPLIED_MIGRATION = "unapplied_migration"
    NEEDED_RESTART = "needed_restart"
    OPEN_QUESTION = "open_question"


class EvidenceKind(StrEnum):
    """Kind of evidence reference a finding rests on (S2)."""

    FILE = "file"
    COMMIT = "commit"
    TASK = "task"
    SPECIFICATION = "specification"
    TEST = "test"
    PROBE = "probe"
    REVIEW = "review"
    MIGRATION = "migration"
    RECORD = "record"
    EVENT = "event"


__all__ = [
    "ActorKind",
    "EvidenceKind",
    "FindingClass",
    "FindingConfidence",
    "FindingSeverity",
    "FindingStatus",
    "PendingSource",
]
