"""Proposal origin and status enums (S5, S12)."""

from enum import IntEnum, StrEnum


class ProposalOrigin(StrEnum):
    """Who or what drafted a proposal."""

    AGENT = "agent"
    REFLECT = "reflect"
    RATIONALE = "rationale"
    HUMAN = "human"


class ProposalStatus(StrEnum):
    """Proposal lifecycle status."""

    PENDING = "PENDING"
    APPLIED = "APPLIED"
    REJECTED = "REJECTED"
    STALE = "STALE"


class ProposalAutomationStatus(StrEnum):
    """Additional migration-backed statuses for tiered apply and undo (S16)."""

    AUTO_APPLIED = "AUTO_APPLIED"
    VETOED = "VETOED"
    REVERTED = "REVERTED"


class ProposalTier(IntEnum):
    """Approval risk tier; Tier 3 is the human-only default (S16)."""

    TIER_2 = 2
    TIER_3 = 3
