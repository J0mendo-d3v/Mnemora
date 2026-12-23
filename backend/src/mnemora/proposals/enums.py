"""Proposal origin and status enums (S5, S12)."""

from enum import StrEnum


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
