"""Finding lifecycle transition rules of S19.

The transition table is enforced in code and every violation raises the typed
``IllegalTransitionError``. A model actor can never set a lifecycle status,
``corrected`` needs an evidence reference supplied by a deterministic check or
the orchestrator, ``waived`` needs a person and a non-empty reason,
``disproven`` needs a reference to a contradicting record, and a protected
finding class can only be disproven by a person.
"""

from __future__ import annotations

from mnemora.process_audit.enums import ActorKind, FindingClass, FindingStatus
from mnemora.process_audit.errors import IllegalTransitionError

ALLOWED_TRANSITIONS: dict[FindingStatus, frozenset[FindingStatus]] = {
    FindingStatus.OPEN: frozenset(
        {
            FindingStatus.ACKNOWLEDGED,
            FindingStatus.CORRECTED,
            FindingStatus.WAIVED,
            FindingStatus.DISPROVEN,
            FindingStatus.EXPIRED,
        }
    ),
    FindingStatus.ACKNOWLEDGED: frozenset(
        {
            FindingStatus.OPEN,
            FindingStatus.CORRECTED,
            FindingStatus.WAIVED,
            FindingStatus.DISPROVEN,
            FindingStatus.EXPIRED,
        }
    ),
    FindingStatus.CORRECTED: frozenset({FindingStatus.OPEN, FindingStatus.EXPIRED}),
    FindingStatus.WAIVED: frozenset({FindingStatus.EXPIRED}),
    FindingStatus.DISPROVEN: frozenset({FindingStatus.EXPIRED}),
    FindingStatus.EXPIRED: frozenset(),
}

PROTECTED_CLASSES: frozenset[FindingClass] = frozenset(
    {
        FindingClass.SECURITY,
        FindingClass.UNVERIFIED_CLAIM,
        FindingClass.PENDING_ITEM,
    }
)

CORRECTED_ACTORS: frozenset[ActorKind] = frozenset(
    {
        ActorKind.CHECK,
        ActorKind.ORCHESTRATOR,
    }
)


def validate_transition(
    *,
    finding_class: FindingClass,
    from_status: FindingStatus,
    to_status: FindingStatus,
    actor_kind: ActorKind,
    reason: str,
    evidence_ref: str | None,
) -> None:
    """Raise ``IllegalTransitionError`` when the transition is not allowed."""
    if actor_kind is ActorKind.MODEL:
        raise IllegalTransitionError("a model actor cannot set a finding lifecycle status")
    if to_status not in ALLOWED_TRANSITIONS[from_status]:
        raise IllegalTransitionError(
            f"transition from {from_status.value} to {to_status.value} is not allowed"
        )
    reference = "" if evidence_ref is None else evidence_ref.strip()
    if to_status is FindingStatus.CORRECTED:
        if actor_kind not in CORRECTED_ACTORS:
            raise IllegalTransitionError(
                "corrected requires the orchestrator or a deterministic check"
            )
        if not reference:
            raise IllegalTransitionError("corrected requires an evidence reference")
    elif to_status is FindingStatus.WAIVED:
        if actor_kind is not ActorKind.PERSON:
            raise IllegalTransitionError("waived requires a person actor")
        if not reason.strip():
            raise IllegalTransitionError("waived requires a non-empty reason")
    elif to_status is FindingStatus.DISPROVEN:
        if not reference:
            raise IllegalTransitionError("disproven requires a reference to a contradicting record")
        if finding_class in PROTECTED_CLASSES and actor_kind is not ActorKind.PERSON:
            raise IllegalTransitionError(
                "a protected finding class can only be disproven by a person"
            )


__all__ = [
    "ALLOWED_TRANSITIONS",
    "CORRECTED_ACTORS",
    "PROTECTED_CLASSES",
    "validate_transition",
]
